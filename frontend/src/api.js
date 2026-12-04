export class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : `请求失败（${status}）`)
    this.status = status
  }
}

export async function request(path, { body, method, signal } = {}) {
  const response = await fetch(`/api/admin${path}`, {
    method: method ?? (body ? 'POST' : 'GET'),
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    signal,
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new ApiError(response.status, payload.detail)
  }
  if (response.status !== 204) return response.json()
}

export function downloadUrl(recordId, type, filename) {
  const path = filename ? encodePath(filename) : ''
  return `/api/admin/runs/${recordId}/${type}${path ? `/${path}` : ''}`
}

export function encodePath(path) {
  return path.split('/').map(encodeURIComponent).join('/')
}

export function outputPath(reference) {
  return reference.slice(reference.indexOf('/') + 1)
}
