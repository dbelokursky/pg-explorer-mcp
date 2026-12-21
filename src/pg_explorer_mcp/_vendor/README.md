# Dependencies in the repository

Pure-Python packages, unpacked from their PyPI wheel files, so that the server runs without pip
and without the network. Every package keeps its `*.dist-info` folder with the license, and
`requirements.txt` lists their exact versions, like pip's `vendor.txt`.

| Package | Version | License | Why |
|---|---|---|---|
| pg8000 | 1.31.6 | BSD-3-Clause | the PostgreSQL driver |
| scramp | 1.5.0 | MIT-0 | SCRAM authentication for pg8000; the version pg8000 pins |
| asn1crypto | 1.5.1 | MIT | needed by scramp |
| python-dateutil | 2.9.0.post0 | Apache-2.0 / BSD-3-Clause | date parsing in pg8000 |
| six | 1.17.0 | MIT | needed by python-dateutil |

SHA-256 of the original wheel files:

```
1ffe27af94fa5b37ce6885b98d591dc75562ff076859bf50ca7729af59345a80  pg8000-1.31.6-py3-none-any.whl
8280608f568e81da9e9c9d69cac1331b836622d9b48bf5c5e400e16129c6d1fa  scramp-1.5.0-py3-none-any.whl
db4e40728b728508912cbb3d44f19ce188f218e9eba635821bb4b68564f8fd67  asn1crypto-1.5.1-py2.py3-none-any.whl
a8b2bc7bffae282281c8140a97d3aa9c14da0b136dfe83f850eea9a5f7470427  python_dateutil-2.9.0.post0-py2.py3-none-any.whl
4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274  six-1.17.0-py3-none-any.whl
```

## Vulnerabilities

`requirements.txt` is a pip manifest for GitHub's dependency graph: by it GitHub knows which
versions are vendored, and Dependabot sends an alert when a vulnerability is found in one of them.
Dependabot looks at the default branch, `main`: it sees the manifest from `develop` after a
release, and the alert closes when the fixed version reaches a release. GitHub does not read
manifests in folders like `vendor/` and `third_party/`; `_vendor/` does not fall under its rule,
and `test_vendor.py` watches that.

Dependabot does not update the packages themselves: there is no `pip` entry in
`.github/dependabot.yml`, because its PR would change only the manifest and fall over on
`check_vendor.py`.

## How to update

One command — it appends the new versions to `requirements.txt`, downloads the wheel files from
PyPI, verifies each against the SHA-256 from its JSON, replaces the packages, rewrites the table
and the hashes above, and calls `check_vendor.py` at the end:

   ```bash
   python3 scripts/update_vendor.py --dry-run pg8000==1.31.6   # only download and verify, changing nothing
   python3 scripts/update_vendor.py pg8000==1.31.6             # replace; without arguments, the manifest's versions
   ```

A version without a pure-Python wheel is refused; a file with someone else's hash is not unpacked.
The dependencies of the package you update are yours to write: a package that left the manifest is
removed, a new one gets `TODO: why` in the table — finish it. Then run all the tests, the
integration ones included. The `test_vendor.py` test (and `python3 scripts/check_vendor.py`)
verifies every file against the hash from its wheel's `RECORD`, and `requirements.txt` against the
versions in the `*.dist-info`: a hand edit inside `src/pg_explorer_mcp/_vendor/`, or a version not
written into the manifest, makes it fail.
