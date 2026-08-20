#!/bin/bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 <job_id>"
  exit 1
fi

scancel "$1"
