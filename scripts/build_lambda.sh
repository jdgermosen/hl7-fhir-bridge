#!/usr/bin/env bash
# Build build/lambda.zip: the app plus its dependencies, compiled for Lambda (Linux, arm64).
# Runs on macOS or Linux: uv downloads Linux wheels instead of building for this machine.
# manylinux_2_28: the Python 3.12 runtime is Amazon Linux 2023 (glibc 2.34).
set -euo pipefail
cd "$(dirname "$0")/.."

rm -rf build/lambda build/lambda.zip
mkdir -p build/lambda

# Exact versions from uv.lock, without dev tools or the local web server (uvicorn).
uv export --frozen --no-dev --no-hashes --no-emit-project --quiet -o build/requirements.txt
uv pip install --quiet --target build/lambda --python-version 3.12 \
  --python-platform aarch64-manylinux_2_28 --only-binary :all: -r build/requirements.txt
cp -R src/hl7_fhir_bridge build/lambda/
find build/lambda -name __pycache__ -type d -prune -exec rm -rf {} +

(cd build/lambda && zip -qr9 ../lambda.zip .)
echo "built build/lambda.zip ($(du -h build/lambda.zip | cut -f1))"
