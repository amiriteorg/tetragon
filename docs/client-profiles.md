# Client profiles

The sales scripts (`scripts/make_sales_booklet.py`, `scripts/export_sales_views.py`) carry no
client's identity. A **client profile** supplies it: the deck's colours, wording, typeface, logos
and default company, and the sales views' palette. Tetragon ships one profile, its own neutral
look; a client's profile lives outside the repository, on the machines that make that client's
material.

## Which profile is used

1. `--profile PATH` on the script;
2. else the file named by the `TETRAGON_PROFILE` environment variable;
3. else the device default, `~/.config/tetragon/profile.json` (a file or a link to one);
4. else Tetragon's neutral profile, [`src/tetragon/data/neutral-profile.json`](../src/tetragon/data/neutral-profile.json).

A profile that is named but missing or invalid stops the script; it never falls back to the
neutral look. That includes a device-default link whose target is gone.

Flags beat the profile: `--company`, `--status`, `--note`, `--font-dir`, `--logo-light` and
`--logo-dark` given on the command line win over the profile's values, so existing invocations
keep their meaning. An empty flag (`--company ""`) is a value too.

To make a client's profile the device default:

```sh
mkdir -p ~/.config/tetragon/profiles
cp client.json ~/.config/tetragon/profiles/client.json
ln -s profiles/client.json ~/.config/tetragon/profile.json
```

## Writing a profile

A profile is JSON, described by the schema
[`src/tetragon/data/client-profile.schema.json`](../src/tetragon/data/client-profile.schema.json),
which also documents every setting. A profile names only what it changes; every other setting
comes from the neutral profile. Relative paths (`font.directory`, `logos.light`, `logos.dark`) are
relative to the profile file's folder. Colours are `#RRGGBB`.

```json
{
  "schema_version": 1,
  "id": "example-client",
  "name": "Example Client",
  "booklet": {
    "company": "Example Client A/S",
    "colors": {"panel": "#203040", "accent": "#e0a030", "cover_fade": "#203040", "hero_fade": "#2a3c50"},
    "font": {"family": "Open Sans", "directory": "fonts"},
    "logos": {"light": "logo-light.png", "dark": "logo-dark.png"}
  }
}
```

| Section | Controls |
|---|---|
| `booklet.colors` | Cover and render-page panel, accent labels, the classic cover's fade, rules, note and arc, and the hero cover's fade colour, fade opacity, rule and address colour. |
| `booklet.text` | Every printed word: cover kickers and field labels, the scope and storeys values (`{count}`), the visual-only scale label, the party-line note, render captions, the default status and note, and the PDF title (`{title}`). |
| `booklet.font` | `directory` holds `<Family>-Regular.ttf`, `-Bold.ttf` and `-Light.ttf` (the family name without spaces). `family: null` takes the one family found there. Without a directory the deck uses Helvetica. |
| `booklet.logos` | Horizontal PNG/JPEG logos for dark (`light`) and white (`dark`) pages; `null` draws the Tetragon wordmark. |
| `booklet.company`, `booklet.author` | Default `--company` and the PDF author. |
| `sales_views` | Wall, roof, joinery, glass and accent colours of the sales views; `--use-project-style` still keeps a project's own. |

## The neutral profile

Tetragon's own look: the Tetragon wordmark, a dark slate panel with a blue accent, English
wording ("PROPOSAL FOR NEW BALCONIES", "CASE NO.", "Illustrative study") and Helvetica.
[`examples/profiles/danish.json`](../examples/profiles/danish.json) shows a partial profile that
changes only the wording, to Danish.

The booklet's sidecar records the company, status, font and logo hashes it used, as before.
