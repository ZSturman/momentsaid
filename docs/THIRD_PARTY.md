# Third-party software

Conversation Archive is released under the [MIT license](../LICENSE). It contains no third-party code. Its dependencies are installed separately by uv or pip under their own licences, all of which allow use with an MIT project. Checked 2026-12-29 against the installed versions in `uv.lock`.

| Licence | Packages |
|---|---|
| MIT | anyio, charset-normalizer, filelock, h11, httpx2 (with BSD), mlx, mlx-metal, mlx-whisper, model2vec, model2vec-rs, more-itertools, PyYAML, setuptools, tiktoken, truststore, urllib3 |
| BSD | click, fsspec, httpcore2, idna, Jinja2, llvmlite (with Apache-2.0), MarkupSafe, mpmath, networkx, numba, numpy (with MIT, Zlib, CC0), packaging (or Apache-2.0), scipy, sympy, torch (with others, all permissive) |
| Apache-2.0 | hf-xet, huggingface_hub, regex (with CNRI-Python), requests, safetensors, tokenizers |
| PSF-2.0 | typing_extensions |
| MPL-2.0 | certifi, tqdm (with MIT). Used unmodified; only changes to their own files would have to be shared |

## Downloaded by the user, never included

| Item | Licence |
|---|---|
| FFmpeg | LGPL or GPL, depending on the build. Homebrew's is GPL. The app runs it as a separate program. Do not bundle it without following its licence |
| Whisper large-v3-turbo (OpenAI) | MIT. The MLX conversion that is downloaded, `mlx-community/whisper-large-v3-turbo`, states no licence of its own |
| potion-base-8M (Minish) | MIT |
| Gemma (Google), optional | Its own terms. Read them before using it |
| LM Studio, optional | Proprietary, with its own terms |

An app bundle that includes the packages above would also have to include their licence texts.

## Names

Marco Polo is a trademark of its owner, Joya Communications. Conversation Archive can import files exported from it and is not affiliated with, endorsed by or sponsored by them. Other product names belong to their owners.
