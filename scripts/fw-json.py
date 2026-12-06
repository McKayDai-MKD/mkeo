"""framework.yaml -> JSON on stdout (给 build.mjs 用，避免在 node 里引 yaml 依赖)。"""
import io
import json
import sys

src = sys.argv[1] if len(sys.argv) > 1 else "sub-projects/mkeo-site-src/framework.yaml"

try:
    import yaml
except ImportError:
    sys.exit("需要 pyyaml:  pip install pyyaml")

data = yaml.safe_load(io.open(src, encoding="utf-8"))
# YAML 里未加引号的 2026-11-29 会被解析成 date 对象，json 默认不认
sys.stdout.buffer.write(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"))
