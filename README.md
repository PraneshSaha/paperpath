# PaperPath

Local-first learning paths through research papers. Type a topic (or drop in papers) and PaperPath
builds a reading path from the foundational paper to the state of the art, then helps you read,
question, quiz and implement each paper.

> Status: v0.1 in progress (M6: remote runners and open problems). See `docs/PLAN.md` and `docs/phases/`.

```bash
uv run paperpath serve      # http://127.0.0.1:7878
uv run paperpath doctor
```

## Platforms

macOS and Linux are supported. On **Windows, use WSL2**: install PaperPath inside your WSL2 Linux
distribution and open the printed address in your Windows browser. Native Windows isn't supported in
v0.1. Exercise runs rely on POSIX process groups, and the SSH runner on OpenSSH and rsync.

## Docs

- [`docs/privacy.md`](docs/privacy.md): what leaves your machine, and when.
- [`docs/runners.md`](docs/runners.md): running exercises locally, over SSH or on RunPod, and the cost guard.

## Data sources and attribution

Paper metadata, citations and TL;DRs come from [Semantic Scholar](https://www.semanticscholar.org/)
(Allen Institute for AI) under the [Semantic Scholar API License Agreement](https://www.semanticscholar.org/product/api/license).
Where Semantic Scholar has no data, it comes from [OpenAlex](https://openalex.org/), which publishes
under [CC0](https://creativecommons.org/publicdomain/zero/1.0/). arXiv metadata and PDFs come from
[arXiv](https://arxiv.org/) ("Thank you to arXiv for use of its open access interoperability").
PaperPath is not affiliated with or endorsed by any of them. Each path shows which source built it.
