import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readMessageEvents } from '../src/messageEvents.ts'

function stream(parts: string[]) {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const part of parts) controller.enqueue(new TextEncoder().encode(part))
      controller.close()
    },
  })
}

test('M6-T05 · reads split events and waits for the complete terminal result', async () => {
  let progress = 0
  const result = await readMessageEvents(stream([
    '{"type":"progress","stage":',
    '"lookup"}\n{"type":"result","result":{"status":"completed","request_id":"turn-1","thread_id":"thread-1","message":"synthetic"}}\n',
  ]), 'thread-1', 'turn-1', () => progress++)
  assert.equal(progress, 1)
  assert.equal(result.message, 'synthetic')
})

test('M6-T05 · rejects incomplete and mismatched results, and preserves failure status', async () => {
  const noop = () => {}
  await assert.rejects(readMessageEvents(stream([
    '{"type":"progress","stage":"lookup"}\n',
  ]), 'thread-1', 'turn-1', noop))
  await assert.rejects(readMessageEvents(stream([
    '{"type":"result","result":{"status":"completed","request_id":"old-turn","thread_id":"thread-1","message":"synthetic"}}\n',
  ]), 'thread-1', 'turn-1', noop))
  await assert.rejects(readMessageEvents(stream([
    '{"type":"error","status":504}\n',
  ]), 'thread-1', 'turn-1', noop), { status: 504 })
})
