#!/usr/bin/env bash
# Build one add-on image for one architecture the way a Home Assistant host builds it locally (the same build
# arguments as release.yml's amd64 build: BUILD_ARCH, BUILD_VERSION, BUILD_FROM from build.yaml, and build.yaml's
# args). WOOW pipeline component-updates/396 (Q600).
#
#   ci/build_addon.sh <addon dir> <arch> <tag>
#
# A non-native arch is built with buildx under QEMU (the workflow sets both up) and loaded into the local docker.
set -euo pipefail
addon="$1" arch="$2" tag="$3"
declare -A platform=([amd64]=linux/amd64 [aarch64]=linux/arm64 [armv7]=linux/arm/v7 [armhf]=linux/arm/v6 [i386]=linux/386)
[ -n "${platform[$arch]:-}" ] || { echo "::error::unknown architecture ${arch}"; exit 2; }
version="$(python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["version"])' "${addon}/config.yaml")"
args=(--build-arg "BUILD_ARCH=${arch}" --build-arg "BUILD_VERSION=${version}")
if [ -f "${addon}/build.yaml" ]; then
  while IFS= read -r arg; do args+=(--build-arg "${arg}"); done < <(python3 - "${addon}/build.yaml" "${arch}" <<'PY'
import sys, yaml
data = yaml.safe_load(open(sys.argv[1])) or {}
base = (data.get('build_from') or {}).get(sys.argv[2])
if base:print(f'BUILD_FROM={base}')
for k, v in (data.get('args') or {}).items():print(f'{k}={v}')
PY
)
fi
docker buildx build --load --platform "${platform[$arch]}" "${args[@]}" -t "${tag}" "${addon}"
echo "built ${tag} (${arch}, ${addon} ${version})"
