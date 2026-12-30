# Model benchmark

How well does a small, cheap language model work Tetragon's tools?
`scripts/benchmark_models.py` measures it with plain requests such as "move the front door 600 mm
to the east". Reading the runs that failed is how the tools' errors, descriptions and results are
improved for every model.

## What it does

1. It makes a two-storey house with 35 elements in an empty workspace and gives the model one
   request, the server's own instructions and its tool list. The model gets no guide, no example
   and no resource, as in most MCP clients.
2. The model calls tools until it answers, or for 24 steps.
3. The project in the workspace is graded, not the answer: the change is there, nothing else
   changed and the layout checks out. Two tasks are graded on the answer too: a count, and a
   change that can't be made.

The ten default tasks: count windows and doors; widen two windows; move the door; delete one
window; make windows taller, asked in Danish; change the roof's pitch and material; add a room;
add a partition with a door; make a door wider than its wall, which has to be refused; and draw a
garden shed from nothing. `build` (needs FreeCAD) and `address` (needs a Datafordeler key) are
extra.

```sh
uv run python scripts/benchmark_models.py --model mistral:ministral-8b-2512 \
  --key-file mistral.key --repeat 2 --out bench-models
uv run python scripts/benchmark_models.py --model ollama:qwen3:4b --out bench-models
```

`--out` gets `results.jsonl` and every conversation. A run the provider cut off is counted apart.
Requests go to the provider, so run it on the house it makes and never on a client's project.

## Results, 2026-12-29

Seven models on Mistral's API, each task twice, the `core` toolset. "0.9.0" is that release; "now"
is the code this page came with.

| Model | Passed, 0.9.0 | Passed, now | Failed calls, 0.9.0 | Failed calls, now | Tokens read per task, 0.9.0 | Now | Cost per task, now |
|---|---|---|---|---|---|---|---|
| `mistral-5-nano` | 19/20 | 20/20 | 4 | 0 | 242,000 | 153,000 | $0.004 |
| `zai-glm-5-3-flash` | 19/20 | 20/20 | 6 | 0 | 213,000 | 112,000 | $0.012 |
| `deepseek-v4-1-flash-1017` | 17/20 | 20/20 | 5 | 0 | 163,000 | 111,000 | $0.019 |
| `mistral-small-2603` | 14/20 | 18/20 | 29 | 5 | 164,000 | 113,000 | $0.017 |
| `ministral-14b-2512` | 14/20 | 18/20 | 23 | 7 | 106,000 | 83,000 | $0.017 |
| `ministral-8b-2512` | 10/20 | 18/20 | 10 | 5 | 105,000 | 92,000 | $0.014 |
| `ministral-3b-2512` | 2/20 | 4/20 | 71 | 76 | 129,000 | 122,000 | $0.012 |
| All | 95/140 | 118/140 | 148 | 93 | 160,000 | 112,000 | $0.013 |

By task, of 14 runs each:

| Task | 0.9.0 | Now |
|---|---|---|
| Shed from nothing | 3 | 7 |
| Room | 6 | 13 |
| Partition with a door | 7 | 12 |
| Count | 9 | 13 |
| Taller windows, in Danish | 9 | 12 |
| Delete a window | 11 | 12 |
| Move the door | 12 | 12 |
| Widen two windows | 12 | 13 |
| Roof pitch and material | 13 | 12 |
| Impossible door | 13 | 12 |

What to make of it:

- **Use `mistral-5-nano` where cost matters.** It passed every run at the lowest cost.
- **`ministral-3b` is too small for this.** It calls tools with invented ids ("your_project_id")
  and, told the right ones, asks the user for them instead of going on.
- **Drawing from nothing is the hardest task.** The usual failures are a wall on the wrong side of
  the building and stopping after the empty project to ask whether to go on.
- **Two runs per task are few.** A difference of one or two runs in a row is chance. The gain over
  all models is not, but the tools were improved on these same tasks, so expect less on others.

Prices are Mistral's of 2026-12-29 and stand in the script.
