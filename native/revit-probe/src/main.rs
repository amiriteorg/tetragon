//! Reads one Revit file and prints three views of it as one JSON object, in feet as saved:
//! every saved element's identity, rvt-rs's typed fields, and its export model.
//!
//! The first two are read from the element records. The export model is a second projection of
//! the same file, so agreement between them proves the join, not the geometry.
//! Paths, user names and parameter values are left out.

use rvt::elements::{saved::saved_elements_strict, typed_json::mvp_typed_view};
use rvt::ifc::entities::IfcEntity;
use rvt::ifc::{ExportOptions, run_export_with_limits};
use rvt::reader::{OpenLimits, RevitFile};
use rvt::walker::{PRODUCTION_ELEMENT_MIN_SCORE, WalkerLimits, iter_elements_with_control};
use serde_json::{Value, json};
use std::error::Error;

const TYPED: [&str; 5] = ["Level", "Wall", "Floor", "Door", "Window"];

fn main() -> Result<(), Box<dyn Error>> {
    let path = std::env::args()
        .nth(1)
        .ok_or("usage: revit-probe <file.rvt>")?;
    let limits = OpenLimits {
        max_file_bytes: 250_000_000,
        max_stream_bytes: 128 << 20,
        ..OpenLimits::default()
    };
    let mut file = RevitFile::open_with_limits(&path, limits)?;
    let release = file.basic_file_info()?.version;

    // A list that isn't complete is reported as unknown, never as fewer elements.
    let (saved, saved_error) = match saved_elements_strict(&mut file) {
        Ok(list) => (serde_json::to_value(list)?, Value::Null),
        Err(error) => (Value::Null, json!(error.to_string())),
    };
    let control = rvt::control::WalkerControl::new();
    let typed: Vec<Value> = iter_elements_with_control(
        &mut file,
        PRODUCTION_ELEMENT_MIN_SCORE,
        WalkerLimits::default(),
        &control,
    )?
    .filter(|element| TYPED.contains(&element.class.as_str()))
    .filter_map(|element| {
        let view = mvp_typed_view(&element)?;
        Some(json!({"id": element.id, "class": element.class, "typed": view}))
    })
    .collect();

    let mut options = ExportOptions::default();
    options.export_decisions = true;
    let run = run_export_with_limits(&mut file, &options, WalkerLimits::default())?;
    let model = &run.model;
    let tag = |index: usize| match model.entities.get(index) {
        Some(IfcEntity::BuildingElement { type_guid, .. }) => type_guid.clone(),
        _ => None,
    };
    let mut elements = Vec::new();
    for (index, entity) in model.entities.iter().enumerate() {
        let IfcEntity::BuildingElement {
            ifc_type,
            storey_index,
            location_feet,
            rotation_radians,
            extrusion,
            solid_shape,
            representation_map_index,
            host_element_index,
            ..
        } = entity
        else {
            continue;
        };
        let id = tag(index);
        let number = id.as_deref().and_then(|text| text.parse::<u32>().ok());
        elements.push(json!({
            "index": index,
            "tag": id,
            "ifc_type": ifc_type,
            "global_id": model.global_ids.elements.get(&index),
            // Resolved here, against the whole list, before anything is filtered.
            "storey": storey_index.and_then(|at| model.building_storeys.get(at)).map(|storey| {
                json!({"name": storey.name, "elevation_ft": storey.elevation_feet})
            }),
            "storey_index": storey_index,
            "host_tag": host_element_index.and_then(tag),
            "host_index": host_element_index,
            "location_ft": location_feet,
            "rotation_rad": rotation_radians,
            "extrusion": extrusion,
            "solid": solid_shape,
            "mapped": representation_map_index.and_then(|at| model.representation_maps.get(at)),
            "opening_cut": model.opening_cuts.get(&index),
            "opening_solid": model.opening_solids.contains_key(&index),
            "size": model.filler_sizes.get(&index),
            "layers": number.and_then(|id| model.element_layers.get(&id)),
        }));
    }
    let voids: Vec<Value> = model
        .entities
        .iter()
        .filter_map(|entity| match entity {
            IfcEntity::VoidOpening { host, .. } => Some(json!({"host_tag": tag(*host)})),
            _ => None,
        })
        .collect();
    // Without each decision's detail, which can hold text from the project.
    let decisions = run.diagnostics.export_decisions.as_ref().map(|log| {
        let kept: Vec<Value> = log
            .entries
            .iter()
            .map(|d| json!({"id": d.element_id, "reason": d.reason, "class": d.class}))
            .collect();
        json!({"dropped": log.dropped, "entries": kept})
    });
    let out = json!({
        "reader": {"name": "rvt-rs", "revision": "f913c2e30f57a0272e9f9cf53b5e350f51f12d1a"},
        "release": release,
        "unit": "ft",
        "saved": saved,
        "saved_error": saved_error,
        "typed": typed,
        "storeys": model.building_storeys,
        "elements": elements,
        "voids": voids,
        "openings_left_out": model.wall_cut_openings_left_out,
        "unread_streams": run.unread.len(),
        "skipped": run.diagnostics.skipped,
        "unsupported": run.diagnostics.unsupported_features,
        "warnings": run.diagnostics.warnings,
        "decisions": decisions,
    });
    serde_json::to_writer(std::io::stdout().lock(), &out)?;
    Ok(())
}
