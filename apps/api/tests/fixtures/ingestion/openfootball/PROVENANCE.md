# openfootball fixtures (decision N12, ADR-031)

Tests serve these files through `httpx.MockTransport` with
`Content-Type: text/plain; charset=utf-8`. No test reaches the real host: pytest runs with
`--disable-socket`.

## `2025-br.1-excerpt.json`: a real excerpt (CC0 1.0)

- **Source:** [openfootball/football.json](https://github.com/openfootball/football.json),
  file `2025/br.1.json`. The data is dedicated to the public domain under
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) (licence review in ADR-029).
- **Pin:** commit `d2e7f3a19cc33c927bc094a6206e6251475cfa20`, resolved on 2026-12-25 with
  `git ls-remote https://github.com/openfootball/football.json refs/heads/master`.
- **Capture:** one request, made once by the project orchestrator on 2026-12-25 (not by CI
  or a test):
  `curl -A "futverso-ingestion/dev (+https://github.com/sthefanoc/futverso)" https://raw.githubusercontent.com/openfootball/football.json/<pin>/2025/br.1.json`.
  The response was `200` with `Content-Type: text/plain; charset=utf-8`.
- **Trimmed:** the first 8 of 380 matches, keeping only `round`, `date`, `time`, `team1`,
  `team2` and `score` (the full file has no player fields). The full file was deleted after
  trimming. A trailing newline was added when the file was committed.
- **SHA-256 of the committed file:**
  `b2d8b4858e4b9ebd7b6d45621575dd27e12d493eda2942aab451c5d673866fad`.
- `score` takes both upstream forms: a list `[home, away]`, and an object `{ft, ht}`.

## `synthetic-shapes.json`: hand-made, fictional

Same shape, with fictional `.example` club names and `SENTINELA-*` marker strings that must
never reach a stored payload, an issue or a DTO. One item each for:

| Index | Shape | Expected |
|---|---|---|
| 0 | list score, `goals1`, `goals2`, `ground` and an unknown key | staged; the extra keys are dropped |
| 1 | object score with `ft`, `ht` and an unknown score key; padded round | staged; round trimmed |
| 2 | no `time` | staged as `date_only` |
| 3 | no `score` | staged as `scheduled` |
| 4 | `team1` is a number | rejected `team1` / `string_type` |
| 5 | `2025-02-30` | rejected `date` / `date_parsing` |
| 6 | `ht` without `ft` | rejected `score.ft` / `missing` |
| 7 | the pair of item 0 again, with another score | `CONFLICTING_DUPLICATE` |
| 8 | not an object | rejected `item` / `dict_type` |
| 9 | `ft`, `et` and `p` | staged; extra-time goals are `et − ft` (upstream `et` is the score after extra time) |
| 10 | no `date` and no `time` | staged as `unknown` |
| 11 | a one-element score list | rejected `score` / `score_pair` |
