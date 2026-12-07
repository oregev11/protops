**[protops](../README.md)** › [Docs](README.md) › Data licences

# Data licences

Every dataset, structure or alignment that ships in this repository, and why it may be redistributed. Models and their weights are in
[model-licences.md](model-licences.md); code and bundled libraries are in the licence file of each ([MIT](../LICENSE) for protops).
`tests/test_data_licences.py` fails when a data file is added outside `tests/` without a row here.

| File | What it is | Licence / source |
|---|---|---|
| `data/petase/5XJH.pdb` | crystal structure of PETase (*Ideonella sakaiensis*), PDB entry 5XJH | wwPDB data are CC0 1.0 ([usage policy](https://www.rcsb.org/pages/usage-policy)); cite the entry |
| `examples/alphafold2/1ubq.pdb`, `examples/openfold3/1ubq.pdb` | ubiquitin, PDB entry 1UBQ | CC0 1.0 (wwPDB), as above |
| `src/protops_app/seed_data/1crn.pdb` | crambin, PDB entry 1CRN, the demo structure `protops seed` loads | CC0 1.0 (wwPDB), as above |
| `examples/openfold3/msa/dhaa_wt.fasta` | the wild-type sequence of haloalkane dehalogenase DhaA | a published natural sequence (a fact, not a creative work) |
| `examples/openfold3/msa/dhaa_256.a3m` | a 256-sequence alignment of DhaA homologues, taken from UniRef100 | UniProt/UniRef data are CC BY 4.0 ([UniProt licence](https://www.uniprot.org/help/license)): attribution to the UniProt Consortium |
| `data/petase/*.fasta`, `data/petase/*.csv`, `data/petase/eda_and_analysis.ipynb` | PETase designs and controls, their scores and the analysis | produced by protops runs and written by the maintainer, released with the repository under MIT; the models that generated the sequences keep their own terms ([model-licences.md](model-licences.md)) |

Small test fixtures under `tests/` (a few PDB headers, FASTA files) are public-domain structures or sequences written for the tests, and are not listed.

Nothing in the repository is larger than 5 MB, and model weights are never committed: images fetch them at build time.
