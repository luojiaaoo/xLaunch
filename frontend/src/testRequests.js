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

function powershellString(value) {
  return `'${value.replace(/['‘’]/g, (quote) => quote + quote)}'`
}

function multipartFile(field, file) {
  const name = file.name.replaceAll('\\', '\\\\').replaceAll('"', '\\"')
  return `-F ${powershellString(`${field}=@"${name}";type=${file.type || 'application/octet-stream'}`)}`
}

export function buildCurlScript({ inputFiles, skillFile, payload }, { origin, adminSystemId }) {
  const parts = [
    `$base = ${powershellString(origin)}`,
    '$token = $env:HARNESS_JWT',
  ]
  if (adminSystemId) {
    parts.push(
      'if (-not $token) {',
      "  if (-not $env:XLAUNCH_ADMIN_COOKIE) { throw 'Set HARNESS_JWT or XLAUNCH_ADMIN_COOKIE first.' }",
      `  $session = curl.exe -fsS -X POST "$base/api/admin${testTokenPath(adminSystemId)}" -b "xlaunch_admin=$env:XLAUNCH_ADMIN_COOKIE" | ConvertFrom-Json`,
      "  if ($LASTEXITCODE -ne 0 -or -not $session.token) { throw 'Test token request failed.' }",
      '  $token = $session.token',
      '}',
    )
  } else {
    parts.push("if (-not $token) { throw 'Set HARNESS_JWT first.' }")
  }
  parts.push('$auth = "Authorization: Bearer $token"')

  const ids = []
  if (inputFiles.length) {
    parts.push(
      '', '# 上传输入文件',
      `$upload = curl.exe -fsS "$base${harnessUrl}${inputUploadPath}" -H $auth ${inputFiles.map((file) => multipartFile('files', file)).join(' ')} | ConvertFrom-Json`,
      "if ($LASTEXITCODE -ne 0 -or -not $upload.run_id) { throw 'Input upload failed.' }",
    )
    ids.push(`$body = $body.Insert(1, ('"run_id":"' + $upload.run_id + '",'))`)
  }
  if (skillFile) {
    parts.push(
      '', '# 上传技能文件',
      `$skill = curl.exe -fsS "$base${harnessUrl}${skillUploadPath}" -H $auth ${multipartFile('file', skillFile)} | ConvertFrom-Json`,
      "if ($LASTEXITCODE -ne 0 -or -not $skill.skill_id) { throw 'Skill upload failed.' }",
    )
    ids.push(`$body = $body.Insert(1, ('"skill_id":"' + $skill.skill_id + '",'))`)
  }

  parts.push(
    '', '# 运行并接收 SSE',
    "$body = @'", JSON.stringify(payload, null, 2), "'@",
    ...ids,
    `$body | curl.exe -fsS -N "$base${harnessUrl}" -H $auth -H 'Content-Type: application/json' -H 'Accept: text/event-stream' --data-binary '@-'`,
  )
  if (payload.output_paths?.length) {
    parts.push(
      '', '# 下载输出文件（每个 output.file 事件可执行一次）',
      '# $url = Read-Host "粘贴 output.file 事件中的 url"',
      '# $filename = [uri]::UnescapeDataString(($url -split "/")[-1])',
      '# curl.exe -fsS "$base$url" -H $auth -o $filename',
    )
  }
  return parts.join('\n')
}
