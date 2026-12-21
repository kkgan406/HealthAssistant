import assert from 'node:assert/strict'
import { test } from 'node:test'
import { branchNotices, citationPath, conversationReply, prepareMessage, removeOrders, waitingReplyProgress } from '../src/consultation.ts'
import type { Reply } from '../src/consultation.ts'

test('FR-02 · prepares the same validated question for submission and retry', () => {
  assert.equal(prepareMessage('  三天，轻微  '), '三天，轻微')
  assert.equal(prepareMessage(' \n\t'), null)
  assert.equal(prepareMessage('字'.repeat(2001)), null)
  assert.equal(prepareMessage('字'.repeat(2000))?.length, 2000)
  assert.equal(prepareMessage('字'.repeat(501), 500), null)
  assert.equal(prepareMessage('😀'.repeat(500), 500), '😀'.repeat(500))
})

test('T27 · clearing purchases leaves citations intact', () => {
  const before: Reply = {
    status: 'completed',
    message: '合成回复',
    citations: [{ evidence_id: 'citation', title: '标题', source: '来源', version: 'v1', audience: 'general' }],
    orders: [{
      order_id: 'order', purchased_at: '2026-12-18T00:00:00Z',
      product_name: '合成商品', status: 'completed', specification: '合成规格',
    }],
    orderStatus: 'completed',
  }
  assert.deepEqual(removeOrders(before), { ...before, orders: [], orderStatus: 'denied' })
  assert.equal(before.orders.length, 1)
})

test('FR-04 · builds a same-origin citation route from a supported audience and identifier', () => {
  const id = '00000000-0000-4000-8000-000000000001'
  assert.equal(citationPath(id, 'adult'), `/api/v1/evidence/${id}?audience=adult`)
  assert.equal(citationPath('../profile', 'general'), null)
  assert.equal(citationPath(id, 'general&other=1'), null)
})

test('T09–T12 · explains only the affected branches and updates order status on revocation', () => {
  const reply: Reply = {
    status: 'degraded', message: '部分查询未完成。', citations: [], orders: [],
    compound: true, knowledgeStatus: 'insufficient_evidence', orderStatus: 'timeout',
  }
  assert.deepEqual(branchNotices(reply), ['知识查询未找到足以支持回答的资料。', '订单查询超时。'])
  assert.deepEqual(branchNotices(removeOrders(reply)), [
    '知识查询未找到足以支持回答的资料。', '当前授权不可用，购买记录已隐藏。',
  ])
  assert.deepEqual(branchNotices({ ...reply, knowledgeStatus: 'completed', orderStatus: 'empty' }), [
    '未查询到符合条件的本人订单。',
  ])
  assert.deepEqual(branchNotices({ ...reply, compound: false }), [])
})

test('M6-T01 · exposes rating only when the API confirms that the turn was saved', () => {
  const response = {
    request_id: 'request', thread_id: 'thread', risk_level: 'information_insufficient',
    status: 'completed', message: '合成回复', citations: [], missing_slots: [], degraded: false,
  } as const
  assert.equal(conversationReply({ ...response, citations: [], missing_slots: [], rating_available: true }, false).ratingAvailable, true)
  assert.equal(conversationReply({ ...response, citations: [], missing_slots: [] }, false).ratingAvailable, false)
})

test('M6-T03 · distinguishes an initial wait, a retry, and a prolonged wait', () => {
  assert.equal(waitingReplyProgress(0, false), 'waiting')
  assert.equal(waitingReplyProgress(0, true), 'retrying')
  assert.equal(waitingReplyProgress(2999, true), 'retrying')
  assert.equal(waitingReplyProgress(3000, true), 'slow')
  assert.equal(waitingReplyProgress(3000, false), 'slow')
})
