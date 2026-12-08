import os
import tempfile

# Tests never write to the real audit log or key.
_tmp = tempfile.mkdtemp(prefix="sentinelgate-test-")
os.environ.setdefault("SENTINELGATE_AUDIT_LOG", os.path.join(_tmp, "audit.jsonl"))
os.environ.setdefault("SENTINELGATE_AUDIT_KEY_FILE", os.path.join(_tmp, "audit.key"))
