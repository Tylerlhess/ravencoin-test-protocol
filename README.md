# Ravencoin test protocol

Independent admit runner for Ravencoin candidate builds. It does not live inside the node repository, so a consensus change and the decision to accept it are separate commits.

```bash
python3 bin/check_version_bits.py /opt/Ravencoin/src/chainparams.cpp
python3 bin/admit.py --source /opt/Ravencoin --suite p2ah --stage version-bits
python3 bin/admit.py --source /opt/Ravencoin --suite p2ah --stage unit
```

Rules for stages, records, and chain reset are in `PROTOCOL.md`. Program rules are in `/home/tyler/ravencoin-program/CHARTER.md`.
