#!/usr/bin/env bash
# 커밋된 코드(HEAD)로 이미지를 빌드해 주간 Cloud Run Job의 이미지만 교체한다.
# 환경변수와 시크릿은 건드리지 않으며 Job을 실행하지 않는다.
#   bash scripts/update_cloud_run.sh [--dry-run]
set -euo pipefail

project=slcc-buzz-agent-dev
region=us-central1
job=slcc-local-campaign-weekly
repository=cloud-run-source-deploy

die() { echo "오류: $*" >&2; exit 1; }

dry_run=false
case ${1:-} in
  "") ;;
  --dry-run) dry_run=true ;;
  *) die "사용법: bash scripts/update_cloud_run.sh [--dry-run]" ;;
esac

cd "$(dirname "${BASH_SOURCE[0]}")/.."
commit=$(git rev-parse --short HEAD)
image="$region-docker.pkg.dev/$project/$repository/$job:$commit"
current=$(gcloud run jobs describe "$job" --project "$project" --region "$region" \
  --format='value(spec.template.spec.template.spec.containers[0].image)')

echo "Job      : $job ($project / $region)"
echo "현재 이미지: $current"
echo "새 이미지  : $image"
echo "빌드 대상  : $(git log -1 --format='%h %s')"

dirty=$(git status --porcelain --untracked-files=no)
if [[ -n $dirty ]]; then
  echo "커밋하지 않은 변경은 배포에 포함되지 않습니다:"
  echo "$dirty"
  [[ $dry_run == true ]] || die "커밋한 뒤 다시 실행하세요."
fi
[[ $dry_run == false ]] || exit 0

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/src"
git archive HEAD | tar -x -C "$work/src"
cat > "$work/cloudbuild.yaml" <<'YAML'
steps:
  - name: gcr.io/cloud-builders/docker
    args: [build, -f, Dockerfile.cloud, -t, "${_IMAGE}", .]
    env: [DOCKER_BUILDKIT=1]
images: ["${_IMAGE}"]
YAML

gcloud builds submit "$work/src" --project "$project" --region "$region" \
  --config "$work/cloudbuild.yaml" --substitutions "_IMAGE=$image"
gcloud run jobs update "$job" --project "$project" --region "$region" --image "$image"

echo "교체 완료: $image"
echo "되돌리기: gcloud run jobs update $job --project $project --region $region --image $current"
