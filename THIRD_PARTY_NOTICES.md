# Third-party notices

Saarthi's own code is under the [MIT License](LICENSE). It uses the open-source software below, under
their own licences. Each package's full licence text ships with it: in the Mac app, under
`Saarthi.app/Contents/Resources/python/lib/python3.12/site-packages/*.dist-info/`.

## Bundled in the Mac app (Saarthi.dmg)

| Component | Licence | Source |
|---|---|---|
| CPython 3.12 (python-build-standalone) | PSF-2.0 (bundled components listed in `python/lib/python3.12/LICENSE.txt`) | python.org, github.com/astral-sh/python-build-standalone |
| openai | Apache-2.0 | github.com/openai/openai-python |
| anthropic | Apache-2.0 | github.com/anthropics/anthropic-sdk-python |
| pyobjc-core and pyobjc-framework-* | MIT | github.com/ronaldoussoren/pyobjc |
| Pillow (with its bundled image libraries) | MIT-CMU | github.com/python-pillow/Pillow |
| PyAutoGUI, PyScreeze, PyTweening, PyGetWindow, PyRect, PyMsgBox | BSD-3-Clause / MIT | github.com/asweigart |
| mss | MIT | github.com/BoboTiG/python-mss |
| python-dotenv | BSD-3-Clause | github.com/theskumar/python-dotenv |
| qrcode | BSD-3-Clause | github.com/lincolnloop/python-qrcode |
| pydantic, pydantic-core, annotated-types, typing-inspection, jiter | MIT | github.com/pydantic |
| httpx2, httpcore2, idna | BSD-3-Clause | |
| h11, anyio, truststore, docstring-parser, pyperclip, rubicon-objc | MIT / BSD | |
| sniffio | MIT OR Apache-2.0 | |
| typing-extensions | PSF-2.0 | |
| opentelemetry-api | Apache-2.0 | github.com/open-telemetry/opentelemetry-python |

PyAutoGUI also installs **MouseInfo** (GPLv3+). Saarthi never uses it, and `scripts/build_app.sh`
removes it from the app, so no GPL code ships in `Saarthi.dmg`.

The list above is from `pip install` of `pyproject.toml` at release 0.2.0. To see exactly what a build
contains, run `.../Contents/Resources/python/bin/python3 -m pip list` against the app (before the build
removes pip), or read the `*.dist-info` folders.

## Website (site/)

| Component | Licence |
|---|---|
| Geist, Geist Mono, Fraunces, Atkinson Hyperlegible (fonts, via Fontsource) | SIL Open Font License 1.1, full text in `site/assets/fonts/LICENSE.txt` |

## Services

Saarthi calls the OpenAI API (and the Anthropic API if you choose Claude) with **your own key**, and the
phone remote uses **Tailscale**. Their terms apply to your use of them. They aren't bundled.

## Trademarks

macOS, Mac and Apple Silicon are trademarks of Apple Inc. OpenAI, Claude, Anthropic and Tailscale are
trademarks of their owners. Saarthi isn't affiliated with or endorsed by any of them.
