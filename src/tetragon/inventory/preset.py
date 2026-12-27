"""Versioned regional inventory presets and verified BBR status code definitions."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

MUNICIPALITY_CODE_RE = re.compile(r"^\d{4}$")

# The 17 whole municipalities in Greater Copenhagen (Amager Øst and Vest are inside 0101).
GREATER_COPENHAGEN_MUNICIPALITIES: dict[str, str] = {
    "0101": "København",
    "0147": "Frederiksberg",
    "0151": "Ballerup",
    "0153": "Brøndby",
    "0155": "Dragør",
    "0157": "Gentofte",
    "0159": "Gladsaxe",
    "0161": "Glostrup",
    "0163": "Herlev",
    "0165": "Albertslund",
    "0167": "Hvidovre",
    "0169": "Høje-Taastrup",
    "0173": "Lyngby-Taarbæk",
    "0175": "Rødovre",
    "0183": "Ishøj",
    "0185": "Tårnby",
    "0187": "Vallensbæk",
}

# Explicit BBR Bygning lifecycle status code list. Unrecognised codes fail closed until mapped.
BBR_STATUS_CODES: dict[str, str] = {
    "1": "Projekteret (planned; not yet constructed)",
    "2": "Under opførelse (under construction)",
    "3": "Delvist opført (partially constructed)",
    "4": "Under nedrivning (under demolition)",
    "5": "Nedrevet (demolished)",
    "6": "Opført (current, physically existing permanent building)",
    "7": "Midlertidigt opført (temporary building; excluded by default)",
    "8": "Historisk / slettet (historical or deleted record)",
    "9": "Fejlregistreret (erroneous registration)",
}

DEFAULT_STATUS_ALLOWLIST: tuple[str, ...] = ("6",)
DEFAULT_STATUS_RATIONALE: str = (
    "Status 6 (Opført) selects current, physically existing permanent BBR Bygning records at the "
    "recorded UTC snapshot instant. Temporary buildings (status 7), planned/under-construction "
    "records (1-3), demolitions (4-5) and historical/erroneous records (8-9) are excluded; any "
    "unrecognised status code fails the run until explicitly mapped."
)

CODE_140_DEFINITION: str = (
    "BBR byg021BygningensAnvendelse = 140 (Etagebolig-bygning, flerfamiliehus eller to-familiehus) "
    "includes both two-family and multifamily residential buildings."
)


def normalize_municipality_code(value: str | int) -> str:
    """Validate and return a four-character Danish municipality code string."""
    if isinstance(value, bool):
        raise ValueError("Municipality code must be a four-character digit string")
    text = str(value).strip()
    if text.isdigit() and len(text) <= 4:
        text = text.zfill(4)
    if not MUNICIPALITY_CODE_RE.fullmatch(text):
        raise ValueError(f"Invalid municipality code {value!r}; expected four digits (e.g. '0101')")
    return text


@dataclass(frozen=True)
class InventoryPreset:
    id: str
    version: str
    description: str
    municipalities: tuple[str, ...]
    municipality_names: dict[str, str]
    use_codes: tuple[str, ...]
    year_min: int
    year_max: int
    min_storeys: int
    status_allowlist: tuple[str, ...] = DEFAULT_STATUS_ALLOWLIST
    status_rationale: str = DEFAULT_STATUS_RATIONALE
    use_code_note: str = CODE_140_DEFINITION

    def __post_init__(self) -> None:
        if not self.municipalities:
            raise ValueError("Preset must include at least one municipality")
        for code in self.municipalities:
            if not MUNICIPALITY_CODE_RE.fullmatch(code):
                raise ValueError(f"Municipality code must be four digits: {code!r}")
        if len(set(self.municipalities)) != len(self.municipalities):
            raise ValueError("Preset municipalities must be unique")
        if self.year_min > self.year_max:
            raise ValueError("year_min must be <= year_max")
        if self.min_storeys < 1:
            raise ValueError("min_storeys must be >= 1")
        if not self.status_allowlist:
            raise ValueError("status_allowlist must not be empty")
        unknown_status = [c for c in self.status_allowlist if c not in BBR_STATUS_CODES]
        if unknown_status:
            raise ValueError(f"Unmapped status codes in allowlist: {unknown_status}")

    def filter_payload(self) -> dict:
        return {
            "preset_id": self.id,
            "preset_version": self.version,
            "municipalities": list(self.municipalities),
            "use_codes": sorted(self.use_codes),
            "year_min": self.year_min,
            "year_max": self.year_max,
            "min_storeys": self.min_storeys,
            "status_allowlist": sorted(self.status_allowlist),
        }

    def filter_hash(self) -> str:
        raw = json.dumps(self.filter_payload(), sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        return hashlib.sha256(raw).hexdigest()

    def with_municipalities(self, codes: list[str] | tuple[str, ...]) -> InventoryPreset:
        """Return a derived preset narrowed to a subset of municipalities (for pilots/tests)."""
        norm = tuple(dict.fromkeys(normalize_municipality_code(c) for c in codes))
        unknown = [c for c in norm if c not in self.municipality_names]
        if unknown:
            raise ValueError(f"Municipalities outside preset {self.id}: {', '.join(unknown)}")
        return InventoryPreset(
            id=self.id,
            version=self.version,
            description=self.description,
            municipalities=norm,
            municipality_names={c: self.municipality_names[c] for c in norm},
            use_codes=self.use_codes,
            year_min=self.year_min,
            year_max=self.year_max,
            min_storeys=self.min_storeys,
            status_allowlist=self.status_allowlist,
            status_rationale=self.status_rationale,
            use_code_note=self.use_code_note,
        )

    def to_dict(self) -> dict:
        return {
            **self.filter_payload(),
            "description": self.description,
            "municipality_count": len(self.municipalities),
            "municipality_names": dict(self.municipality_names),
            "status_rationale": self.status_rationale,
            "use_code_note": self.use_code_note,
            "filter_hash": self.filter_hash(),
        }


GREATER_COPENHAGEN_1850_1970 = InventoryPreset(
    id="greater-copenhagen-1850-1970",
    version="1.0.0",
    description=(
        "Physically existing 1850-1970 multi-storey residential buildings (BBR code 140, >=3 storeys) "
        "across the 17 Greater Copenhagen municipalities (Amager Øst and Vest are inside 0101)."
    ),
    municipalities=tuple(GREATER_COPENHAGEN_MUNICIPALITIES.keys()),
    municipality_names=dict(GREATER_COPENHAGEN_MUNICIPALITIES),
    use_codes=("140",),
    year_min=1850,
    year_max=1970,
    min_storeys=3,
    status_allowlist=DEFAULT_STATUS_ALLOWLIST,
    status_rationale=DEFAULT_STATUS_RATIONALE,
    use_code_note=CODE_140_DEFINITION,
)

PRESETS: dict[str, InventoryPreset] = {
    GREATER_COPENHAGEN_1850_1970.id: GREATER_COPENHAGEN_1850_1970,
}


def get_preset(preset_id: str) -> InventoryPreset:
    if preset_id not in PRESETS:
        known = ", ".join(sorted(PRESETS))
        raise ValueError(f"Unknown inventory preset {preset_id!r}; available: {known}")
    return PRESETS[preset_id]


def list_presets() -> list[dict]:
    return [preset.to_dict() for preset in PRESETS.values()]
