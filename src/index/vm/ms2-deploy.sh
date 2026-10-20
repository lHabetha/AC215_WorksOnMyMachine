#!/usr/bin/env bash
# ms2-deploy.sh IP BUILD_ID : copy code (SRC = dir with repo.tgz, GIT_SHA, ms2-build.sh) to the VM and start (or resume) the build in tmux
set -euo pipefail
IP=$1; BUILD_ID=$2
O="-i $HOME/.ssh/google_compute_engine -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=20"
ssh $O linushabetha@$IP 'mkdir -p ~/ms2'
scp $O ${SRC:-.}/repo.tgz ${SRC:-.}/GIT_SHA ${SRC:-.}/ms2-build.sh linushabetha@$IP:ms2/
ssh $O linushabetha@$IP "chmod +x ~/ms2/ms2-build.sh; tmux new -d -s ms2 '/home/linushabetha/ms2/ms2-build.sh $BUILD_ID'; sleep 2; tmux ls"
