#!/bin/bash
#SBATCH -J array_demo
#SBATCH -p normal
#SBATCH -N 1
#SBATCH -n 1
#SBATCH --array=1-20
#SBATCH -o logs/%x-%A_%a.out
#SBATCH -e logs/%x-%A_%a.err

set -euo pipefail
mkdir -p logs

echo "Array master job: ${SLURM_ARRAY_JOB_ID}"
echo "Array task id: ${SLURM_ARRAY_TASK_ID}"

# Example: each task consumes a different input file.
INPUT="inputs/input_${SLURM_ARRAY_TASK_ID}.txt"
OUTPUT="results/output_${SLURM_ARRAY_TASK_ID}.txt"
mkdir -p results

python process_one.py --input "${INPUT}" --output "${OUTPUT}"
