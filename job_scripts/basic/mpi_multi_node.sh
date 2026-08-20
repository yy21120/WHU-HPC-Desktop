#!/bin/bash
#SBATCH -J mpi_demo
#SBATCH -p normal
#SBATCH -N 2
#SBATCH --ntasks-per-node=32
#SBATCH -o logs/%x-%j.out
#SBATCH -e logs/%x-%j.err

set -euo pipefail
mkdir -p logs

echo "Job ID: ${SLURM_JOB_ID}"
echo "Node list: ${SLURM_JOB_NODELIST}"
echo "Start time: $(date)"

# Load modules according to the software stack on the cluster.
# module purge
# module load mpi

mpirun ./your_mpi_program

echo "End time: $(date)"
