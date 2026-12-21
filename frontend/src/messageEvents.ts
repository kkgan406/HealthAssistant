import type { components } from './api-schema'

type MessageResponse = components['schemas']['MessageResponse']
export const MESSAGE_EVENT_MEDIA_TYPE = 'application/x-ndjson'
const EVENT_LENGTH_LIMIT = 256 * 1024

export class MessageEventError extends Error {
  readonly status: number

  constructor(status: number) {
    super(`Message stream failed with status ${status}`)
    this.status = status
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export async function readMessageEvents(
  body: ReadableStream<Uint8Array>, threadId: string, requestId: string, onLookup: () => void,
): Promise<MessageResponse> {
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let pending = ''
  let final: MessageResponse | undefined
  let lookupSeen = false
  try {
    while (true) {
      const { done, value } = await reader.read()
      pending += decoder.decode(value, { stream: !done })
      let newline = pending.indexOf('\n')
      while (newline !== -1) {
        if (final || newline > EVENT_LENGTH_LIMIT) throw new Error('Invalid message event')
        const frame: unknown = JSON.parse(pending.slice(0, newline))
        pending = pending.slice(newline + 1)
        newline = pending.indexOf('\n')
        if (!isRecord(frame)) throw new Error('Invalid message event')
        if (frame.type === 'progress' && frame.stage === 'lookup' && !lookupSeen) {
          lookupSeen = true
          onLookup()
        } else if (frame.type === 'error' && typeof frame.status === 'number'
          && Number.isInteger(frame.status) && frame.status >= 400 && frame.status <= 599) {
          throw new MessageEventError(frame.status)
        } else if (frame.type === 'result' && isRecord(frame.result)
          && frame.result.thread_id === threadId && frame.result.request_id === requestId
          && typeof frame.result.message === 'string' && typeof frame.result.status === 'string') {
          final = frame.result as MessageResponse
        } else {
          throw new Error('Invalid message event')
        }
      }
      if (pending.length > EVENT_LENGTH_LIMIT) throw new Error('Message event is too large')
      if (done) break
    }
    if (pending || !final) throw new Error('Incomplete message stream')
    return final
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
