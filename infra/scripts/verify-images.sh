#!/usr/bin/env bash

resolve_and_verify_image() {
  local service="$1"
  local image_ref="${IMAGE_PREFIX}/${service}:${IMAGE_TAG}"
  local digest_var
  local image_var
  case "${service}" in
    api)
      digest_var=API_IMAGE_DIGEST
      image_var=API_IMAGE
      ;;
    worker)
      digest_var=WORKER_IMAGE_DIGEST
      image_var=WORKER_IMAGE
      ;;
    *)
      echo "Unsupported image service: ${service}" >&2
      return 1
      ;;
  esac
  local digest="${!digest_var:-}"

  if [[ -z "${digest}" ]]; then
    digest="$(docker buildx imagetools inspect "${image_ref}" \
      | awk '/Digest:/ { print $2; exit }')"
  fi
  if [[ ! "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "${service} image must resolve to an immutable sha256 digest" >&2
    return 1
  fi

  if [[ "${STAKES_ENVIRONMENT:-production}" == "production" && "${VERIFY_IMAGE_SIGNATURES}" != "true" ]]; then
    echo "VERIFY_IMAGE_SIGNATURES must be true in production" >&2
    return 1
  fi
  if [[ "${VERIFY_IMAGE_SIGNATURES}" == "true" ]]; then
    if ! command -v cosign >/dev/null 2>&1; then
      echo "cosign is required to verify production images" >&2
      return 1
    fi
    cosign verify \
      --certificate-oidc-issuer "${COSIGN_CERTIFICATE_OIDC_ISSUER}" \
      --certificate-identity-regexp "${COSIGN_CERTIFICATE_IDENTITY_REGEXP}" \
      "${image_ref}@${digest}" >/dev/null
  fi

  printf -v "${image_var}" '%s@%s' "${IMAGE_PREFIX}/${service}" "${digest}"
  export "${image_var}"
}

verify_images() {
  : "${IMAGE_TAG:?IMAGE_TAG is required}"
  : "${IMAGE_PREFIX:?IMAGE_PREFIX is required}"
  : "${VERIFY_IMAGE_SIGNATURES:=true}"
  : "${COSIGN_CERTIFICATE_OIDC_ISSUER:=https://token.actions.githubusercontent.com}"
  : "${COSIGN_CERTIFICATE_IDENTITY_REGEXP:=^https://github.com/VinodBobby/stakes/.github/workflows/ci.yml@refs/heads/main$}"
  resolve_and_verify_image api
  resolve_and_verify_image worker
}
