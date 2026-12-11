# Interactive Math Atlas Demo

A zero-build, single-file interactive atlas of 41 mathematical ideas behind machine learning, from maximum likelihood estimation to self-play.

The atlas provides mathematical background for readers of the project's literature and experiments. See the [project introduction](INTRO.md) for its role and intended audience.

- Open `demo/index.html` in a browser, or run `python3 -m http.server 8000` from the repository root and visit [the local demo](http://localhost:8000/demo/).
- The first visit opens in English. Use the language button in the header to switch to Chinese or back to English. Your browser remembers the selection.
- Tailwind CSS, KaTeX 0.16.11, and Google Fonts load over the internet.
- For GitHub Pages, the root `index.html` redirects to `demo/index.html`. A repository admin can configure Pages to deploy from the root of `main`.

## What is in the page

| Layer | Content |
| --- | --- |
| 41 module cards | Six groups: foundations (8), models (7), training & generalisation (9), interpretability (3), vision & modern architectures (7), decision making & RL (7). Each card has a KaTeX formula, a live Retina-aware canvas, controls, prerequisite / next / related links, and at least one external reference. |
| Concept map | 41 clickable nodes and 47 "derivation bridges" (edges). Selecting a node highlights upstream/downstream dependencies; selecting an edge shows a mathematical equivalence with rendered formulas. |
| Learning paths | Five guided routes (A-E) that chain modules from basic to advanced, with jump-to-card buttons. |
| Interactions | 46 range sliders, canvas click targets, step/animate buttons, live numerical readouts, and a category filter bar. |
| Bilingual layer | A ZH/EN phrase dictionary applied to DOM text, map labels, and canvas annotations. |

Most modules compute real quantities, such as the Beta-Binomial posterior, ridge regression, Shapley values, and Bellman value iteration. Some modules use illustrative analytic curves. See the [demo review](REVIEW.md) for examples.

## Documentation

- [Introduction](INTRO.md) covers the atlas's role and intended audience.
- [Review](REVIEW.md) records the original assessment and subsequent fixes.

## Known limitations (summary)

1. Remote CDN dependencies (Tailwind Play CDN warns that it is not for production use) mean the page is not offline-safe.
2. Most translations still rely on a phrase dictionary. When changing a label, check both languages.
3. Several long display formulas overflow horizontally on narrow cards; shorter cards show large empty bands because `justify-between` stretches them to the tallest card in the row.
4. Synthetic curves are not consistently labelled as illustrative, and 16 of 41 cards have no "Why it matters" prose block.
5. References are orientation-grade: mostly Wikipedia entries plus 10 verified primary arXiv papers, without inline citation anchors, access dates, or versioning.

These are observations about the artifact, not research conclusions. They are documented so the demo can be improved without changing its content.
