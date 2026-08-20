#!/bin/bash
#SBATCH -J matlab_demo
#SBATCH -p normal
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 4
#SBATCH -t 00:10:00
#SBATCH -D /scratch/your_username
#SBATCH -o logs/%x-%j.out
#SBATCH -e logs/%x-%j.err

set -euo pipefail
mkdir -p logs

echo "Job ID: ${SLURM_JOB_ID}"
echo "Node list: ${SLURM_JOB_NODELIST}"
echo "Workdir: $(pwd)"
echo "Start time: $(date)"

# Adjust the module name to match the cluster environment.
# module purge
# module load matlab

matlab -nodisplay -nosplash -r "try, run('main.m'); catch e, disp(getReport(e, 'extended')); exit(1); end; exit(0);"

echo "End time: $(date)"
