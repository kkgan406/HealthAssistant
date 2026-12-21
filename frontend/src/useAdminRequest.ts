import { onBeforeUnmount, ref } from 'vue'
import { ApiError } from './api'

export function useAdminRequest(onDenied?: (message: string) => void) {
  const busy = ref(false)
  const error = ref('')
  let pending: AbortController | null = null

  async function run(work: (signal: AbortSignal) => Promise<void>) {
    if (pending) return
    const request = new AbortController()
    pending = request
    busy.value = true
    error.value = ''
    try {
      await work(request.signal)
    } catch (reason) {
      if (request.signal.aborted) return
      const status = reason instanceof ApiError ? reason.status : null
      if (status === 401 || status === 403) {
        error.value = '当前令牌没有所选角色的权限，或令牌已失效。'
        onDenied?.(error.value)
      } else {
        error.value = status === 409 ? '操作与当前服务端状态冲突，请重新读取后确认。'
          : status === 422 ? '提交内容有误，请核对字段。'
            : '暂时无法完成操作，请稍后重试。'
      }
    } finally {
      if (pending === request) {
        pending = null
        busy.value = false
      }
    }
  }

  onBeforeUnmount(() => pending?.abort())
  return { busy, error, run }
}
