/**
 * 复制到剪贴板。
 *
 * 生产环境通常为 HTTP 内网地址（非安全上下文），navigator.clipboard 不可用，
 * 必须回退到 execCommand；两个分支都失败才返回 false，让调用方提示手动复制。
 */
export async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch (error) {
      // 继续走回退方案
    }
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.top = '-1000px'
    document.body.appendChild(area)
    area.select()
    area.setSelectionRange(0, text.length)
    const done = document.execCommand('copy')
    document.body.removeChild(area)
    return done
  } catch (error) {
    return false
  }
}

/** 二维数组 → Tab 分隔文本（粘到 Excel 里就是表格）。 */
export function toTableText(header, rows) {
  return [header, ...rows].map((row) => row.join('\t')).join('\n')
}
