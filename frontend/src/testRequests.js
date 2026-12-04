import { hmac } from '@noble/hashes/hmac.js'
import { sha256 } from '@noble/hashes/sha2.js'

export const harnessUrl = '/api/harness'
export const inputUploadPath = '/input'
export const skillUploadPath = '/skill'

export function testTokenPath(systemId) {
  return `/systems/${encodeURIComponent(systemId)}/test-token`
}

const encoder = new TextEncoder()

function base64Url(bytes) {
  return btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}

export function signTestToken(systemId, secret) {
  const header = base64Url(encoder.encode(JSON.stringify({ alg: 'HS256', typ: 'JWT' })))
  const exp = Math.floor(Date.now() / 1000) + 15 * 60
  const claims = base64Url(encoder.encode(JSON.stringify({ iss: systemId, exp })))
  const message = `${header}.${claims}`
  const signature = hmac(sha256, encoder.encode(secret), encoder.encode(message))
  return `${message}.${base64Url(signature)}`
}

function bashString(value) {
  return `'${value.replaceAll("'", "'\\''")}'`
}

function multipartFile(field, file) {
  const name = file.name.replaceAll('\\', '\\\\').replaceAll('"', '\\"')
  return `-F ${bashString(`${field}=@"./${name}";type=${file.type || 'application/octet-stream'}`)}`
}

export function buildCurlScript({ inputFiles, skillFile, payload }, { origin, adminSystemId }) {
  const parts = [
    '(',
    '  set -e -o pipefail',
    `  base=${bashString(origin)}`,
  ]
  if (adminSystemId) {
    parts.push(
      '  token=${HARNESS_JWT:-}',
      '  if [[ -z "$token" ]]; then',
      '    : "${XLAUNCH_ADMIN_COOKIE:?Set HARNESS_JWT or XLAUNCH_ADMIN_COOKIE first.}"',
      `    token=$(curl -fsS -X POST "$base/api/admin${testTokenPath(adminSystemId)}" -b "xlaunch_admin=$XLAUNCH_ADMIN_COOKIE" |`,
      "      jq -ej '.token | strings | select(length > 0)')",
      '  fi',
    )
  } else {
    parts.push('  token=${HARNESS_JWT:?Set HARNESS_JWT first.}')
  }
  parts.push('  auth="Authorization: Bearer $token"')

  const uploadFields = []
  if (inputFiles.length) {
    parts.push(
      '', '  # 上传输入文件',
      `  run_id=$(curl -fsS "$base${harnessUrl}${inputUploadPath}" -H "$auth" \\`,
      `    ${inputFiles.map((file) => multipartFile('files', file)).join(' \\\n    ')} |`,
      "    jq -ej '.run_id | strings | select(length > 0)')",
    )
    uploadFields.push('run_id')
  }
  if (skillFile) {
    parts.push(
      '', '  # 上传技能文件',
      `  skill_id=$(curl -fsS "$base${harnessUrl}${skillUploadPath}" -H "$auth" \\`,
      `    ${multipartFile('file', skillFile)} |`,
      "    jq -ej '.skill_id | strings | select(length > 0)')",
    )
    uploadFields.push('skill_id')
  }

  parts.push('', '  # 运行并接收 SSE', "  body=$(cat <<'JSON'", JSON.stringify(payload, null, 2), 'JSON', '  )')
  if (uploadFields.length) {
    const args = uploadFields.map((field) => `--arg ${field} "$${field}"`).join(' ')
    const fields = uploadFields.map((field) => `${field}: $${field}`).join(', ')
    parts.push(`  body=$(jq -c ${args} '. + {${fields}}' <<< "$body")`)
  }
  parts.push(
    `  curl -fsS -N "$base${harnessUrl}" -H "$auth" \\`,
    `    -H 'Content-Type: application/json' -H 'Accept: text/event-stream' --data-binary '@-' <<< "$body"`,
  )
  if (payload.output_files?.length) {
    parts.push(
      '', '  # 取消以下三行的注释，运行结束后可下载输出文件。',
      '  # read -r -p "粘贴 output.file 事件中的 url: " url',
      '  # read -r -p "输入保存文件名: " filename',
      '  # curl -fsS "$base$url" -H "$auth" -o "$filename"',
    )
  }
  return [...parts, ')'].join('\n')
}
