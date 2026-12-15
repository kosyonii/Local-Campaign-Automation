#!/usr/bin/env bash
# 커밋된 코드(HEAD)로 이미지를 빌드해 주간 Cloud Run Job의 이미지를 교체하고,
# config.yaml의 재시도 횟수와 제한 시간을 적용한다.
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

# config.yaml의 cloud 항목 값을 읽는다. weekly_batch가 쓰는 값과 같아야 한다.
cloud_setting() {
  awk -v key="$1:" '
    { sub(/\r$/, "") }
    /^cloud:/ { inside = 1; next }
    /^[^ #]/ { inside = 0 }
    inside && $1 == key { print $2; exit }
  ' config.yaml
}
max_retries=$(cloud_setting max_retries)
task_timeout=$(cloud_setting task_timeout_seconds)
[[ $max_retries =~ ^[0-9]+$ && $task_timeout =~ ^[0-9]+$ ]] ||
  die "config.yaml의 cloud.max_retries와 cloud.task_timeout_seconds를 확인하세요."

commit=$(git rev-parse --short HEAD)
image="$region-docker.pkg.dev/$project/$repository/$job:$commit"
job_value() {
  gcloud run jobs describe "$job" --project "$project" --region "$region" \
    --format="value(spec.template.spec.template.spec.$1)"
}
current=$(job_value 'containers[0].image')
current_retries=$(job_value maxRetries)
current_timeout=$(job_value timeoutSeconds)

echo "Job      : $job ($project / $region)"
echo "현재 이미지: $current"
echo "새 이미지  : $image"
echo "빌드 대상  : $(git log -1 --format='%h %s')"
echo "자동 재시도: ${current_retries:-0}회 -> ${max_retries}회"
echo "제한 시간  : ${current_timeout}초 -> ${task_timeout}초"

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
gcloud run jobs update "$job" --project "$project" --region "$region" --image "$image" \
  --max-retries "$max_retries" --task-timeout "$task_timeout"

echo "교체 완료: $image"
echo "되돌리기: gcloud run jobs update $job --project $project --region $region --image $current --max-retries ${current_retries:-0} --task-timeout $current_timeout"
