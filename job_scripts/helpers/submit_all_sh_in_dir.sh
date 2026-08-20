#!/bin/bash
set -euo pipefail

DIR="${1:-.}"

find "${DIR}" -maxdepth 1 -type f -name "*.sh" -print0 | while IFS= read -r -d '' script; do
  echo "Submitting ${script}"
  sbatch "${script}"
done
