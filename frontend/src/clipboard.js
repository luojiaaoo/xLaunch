export async function copyText(value) {
  if (navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(value)
      return
    } catch {
      // Fall back when clipboard permissions or an insecure origin block the Clipboard API.
    }
  }
  const field = document.createElement('textarea')
  const previousFocus = document.activeElement
  field.value = value
  field.readOnly = true
  field.style.cssText = 'position:fixed;opacity:0;pointer-events:none'
  document.body.append(field)
  try {
    field.select()
    if (!document.execCommand('copy')) throw new Error('无法写入剪贴板。')
  } finally {
    field.remove()
    previousFocus?.focus()
  }
}
