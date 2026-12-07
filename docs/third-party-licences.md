**[protops](../README.md)** › [Docs](README.md) › Third-party licences

# Third-party licences

protops is [MIT](../LICENSE). This page lists what else is in the repository or installed with it, under which licence, and why that
is compatible with publishing the code and the platform image. Model code and weights (fetched by `models/*/Dockerfile`, never
stored here) are in [model-licences.md](model-licences.md).

**Result:** no dependency is GPL, AGPL, SSPL, non-commercial or without a licence. Two are weak copyleft and fine as used:
`certifi` (MPL-2.0: we use it unmodified) and `psycopg2-binary` (LGPL with the OpenSSL exception: installed as a separate package,
not copied into this repo, which LGPL allows for any licence of the combined work).
`biopython` is under the Biopython licence (a permissive BSD-style agreement, dual-licensed with BSD-3-Clause).

## Files in this repository that are not original code

| What | Where | Licence / source | Note |
|---|---|---|---|
| 3Dmol.js (minified) | `src/protops_app/static/vendor/3Dmol-min.js` | BSD-3-Clause, University of Pittsburgh and contributors (includes GLmol, Three.js, jQuery code) | the licence text is kept next to it: [3Dmol.LICENSE.txt](../src/protops_app/static/vendor/3Dmol.LICENSE.txt) |
| PETase crystal structure | `data/petase/5XJH.pdb` | Protein Data Bank entry 5XJH; PDB data are released under CC0 1.0 ([usage policy](https://www.rcsb.org/pages/usage-policy)) | cite the entry when you reuse it |
| PETase designs, controls and their scores | `data/petase/*.fasta`, `*.csv`, the notebook | produced by protops runs of the models in `models/` and written by the maintainer | the sequences come from models whose output terms are in [model-licences.md](model-licences.md) *(maintainer to confirm that none restricts the use of its outputs, before the first public release)* |
| Logo | `LOGO.png` | made by the maintainer for this project, MIT with the rest of the repo | *(maintainer to confirm)* |
| RFdiffusion example images | `examples/rfdiffusion/images/*.png` | rendered by the maintainer from runs of the example in this repo | *(maintainer to confirm)* |

No fonts, other images, or other copied source files are in the tree; there is no `node_modules`. Anything new that is copied in needs a row here.

## Build and CI inputs (not redistributed, listed for completeness)

| What | Licence |
|---|---|
| Docker base images `python:*-slim` (Debian) and `alpine:3.20` | the image's own mix of permissive and GPL system packages; we build on top of them. The only image we publish is the platform image; its layers keep their licences |
| GitHub Actions `actions/checkout`, `actions/setup-python`, `docker/*`, `hashicorp/setup-terraform` | MIT (`hashicorp/setup-terraform`: MPL-2.0); used in CI only, not shipped |

## Python dependencies

Generated from `Pipfile.lock` and the installed metadata. To refresh after changing the lock:
`pipenv run python scripts/audit_licences.py --markdown`, and paste the rows between the markers.
`tests/test_third_party_licences.py` fails if this table is out of date, or if any package is GPL/AGPL/SSPL/non-commercial or has no licence.

<!-- licence-table:start -->
| Package | Version | Licence | Used by |
|---|---|---|---|
| alembic | 1.20.1 | MIT | runtime |
| annotated-doc | 0.0.7 | MIT | runtime |
| annotated-types | 0.8.0 | MIT | runtime |
| anyio | 4.16.0 | MIT | dev |
| asttokens | 3.0.2 | Apache 2.0 | dev |
| biopython | 1.88 | LicenseRef-Biopython-License-Agreement | runtime |
| boto3 | 1.44.13 | Apache-2.0 | dev |
| botocore | 1.44.13 | Apache-2.0 | dev |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) | dev |
| cffi | 2.1.1 | MIT-0 | dev |
| cfgv | 3.5.0 | MIT | dev |
| charset-normalizer | 3.5.3 | MIT | dev |
| click | 8.5.1 | BSD-3-Clause | runtime |
| cloudpickle | 3.1.3 | BSD-3-Clause | dev |
| comm | 0.2.3 | BSD License | dev |
| contourpy | 1.3.3 | BSD License | dev |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | dev |
| cycler | 0.12.1 | BSD License | dev |
| debugpy | 1.8.22 | MIT License | dev |
| distlib | 0.4.4 | Python Software Foundation License | dev |
| docker | 7.2.0 | Apache-2.0 | runtime |
| executing | 2.3.0 | MIT License | dev |
| fastapi | 0.165.0 | MIT | runtime |
| filelock | 4.3.2 | MIT | dev |
| fonttools | 4.69.1 | MIT | dev |
| h11 | 0.16.0 | MIT License | dev |
| httpcore | 1.0.9 | BSD-3-Clause | runtime |
| httpcore2 | 2.16.2 | BSD-3-Clause | dev |
| httpx | 0.29.0 | BSD-3-Clause | runtime |
| httpx2 | 2.16.2 | BSD-3-Clause | dev |
| identify | 2.6.20 | MIT | dev |
| idna | 3.20 | BSD-3-Clause | dev |
| iniconfig | 2.3.1 | MIT | dev |
| ipykernel | 7.4.0 | BSD-3-Clause | dev |
| ipython | 9.19.1 | BSD-3-Clause | dev |
| ipython-pygments-lexers | 1.1.1 | BSD License | dev |
| jedi | 0.20.1 | MIT License | dev |
| jmespath | 1.1.0 | MIT License | dev |
| joblib | 1.6.0 | BSD-3-Clause | dev |
| jupyter-client | 8.10.0 | BSD License | dev |
| jupyter-core | 5.9.1 | BSD-3-Clause | dev |
| kiwisolver | 1.5.1 | BSD License | dev |
| mako | 1.4.3 | MIT | runtime |
| markupsafe | 3.0.4 | BSD-3-Clause | dev |
| matplotlib | 3.11.2 | Python Software Foundation License | dev |
| matplotlib-inline | 0.2.2 | BSD-3-Clause | dev |
| moto | 5.2.6 | Apache-2.0 | dev |
| narwhals | 2.29.0 | MIT | dev |
| nest-asyncio2 | 1.7.4 | BSD License | dev |
| nodeenv | 1.12.0 | BSD License | dev |
| numpy | 2.4.6 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | dev |
| opentelemetry-api | 1.45.2 | Apache-2.0 | runtime |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | dev |
| pandas | 3.1.1 | BSD-3-Clause | dev |
| parso | 0.8.7 | MIT License | dev |
| pexpect | 4.9.0 | ISC License (ISCL) | dev |
| pillow | 13.0.0 | MIT-CMU | dev |
| platformdirs | 4.14.9 | MIT | dev |
| pluggy | 1.7.0 | MIT License | dev |
| pre-commit | 4.7.0 | MIT | dev |
| prompt-toolkit | 3.0.53 | BSD License | dev |
| psutil | 7.2.2 | BSD-3-Clause | dev |
| psycopg2-binary | 2.9.13 | GNU Library or Lesser General Public License (LGPL) | runtime |
| ptyprocess | 0.7.0 | ISC License (ISCL) | dev |
| pure-eval | 0.2.4 | MIT License | dev |
| py-partiql-parser | 0.6.3 | MIT | dev |
| pycparser | 3.12 | BSD-3-Clause | dev |
| pydantic | 2.14.4 | MIT | runtime |
| pydantic-core | 2.50.5 | MIT | runtime |
| pygments | 2.21.0 | BSD-2-Clause | dev |
| pyparsing | 3.3.3 | MIT | dev |
| pytest | 9.2.0 | MIT | dev |
| python-dateutil | 2.9.0.post0 | BSD License; Apache Software License | dev |
| python-discovery | 1.9.8 | MIT | dev |
| python-multipart | 0.0.34 | Apache-2.0 | runtime |
| pyyaml | 6.0.4 | MIT License | dev |
| pyzmq | 27.3.0 | BSD-3-Clause | dev |
| requests | 2.34.2 | Apache Software License | dev |
| responses | 0.26.3 | Apache-2.0 | dev |
| s3transfer | 0.19.3 | Apache Software License | dev |
| scikit-learn | 1.9.1 | BSD-3-Clause | dev |
| scipy | 1.17.1 | BSD License | dev |
| six | 1.17.0 | MIT License | dev |
| sqlalchemy | 2.1.9 | MIT | runtime |
| sqlparse | 0.6.1 | BSD License | runtime |
| stack-data | 0.6.3 | MIT License | dev |
| starlette | 1.10.0 | BSD-3-Clause | runtime |
| threadpoolctl | 3.8.0 | BSD-3-Clause | dev |
| tornado | 6.6.1 | Apache Software License | dev |
| traitlets | 5.16.1 | BSD License | dev |
| truststore | 0.10.5 | MIT | dev |
| typing-extensions | 4.16.0 | PSF-2.0 | dev |
| typing-inspection | 0.4.5 | MIT | runtime |
| urllib3 | 2.8.0 | MIT | dev |
| uvicorn | 0.55.0 | BSD-3-Clause | runtime |
| virtualenv | 21.15.14 | MIT | dev |
| wcwidth | 0.9.5 | MIT License | dev |
| werkzeug | 3.1.9 | BSD-3-Clause | dev |
| xmltodict | 1.0.4 | MIT | dev |
<!-- licence-table:end -->
