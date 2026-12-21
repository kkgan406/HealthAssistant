import assert from 'node:assert/strict'
import { test } from 'node:test'
import { pendingIssueCategory } from '../src/turnIssue.ts'

test('M6-T02 · submits only an allowed category that differs from the saved choice', () => {
  assert.equal(pendingIssueCategory('', undefined), null)
  assert.equal(pendingIssueCategory('arbitrary-text', undefined), null)
  assert.equal(pendingIssueCategory('constructor', undefined), null)
  assert.equal(pendingIssueCategory('citation', 'citation'), null)
  assert.equal(pendingIssueCategory('orders', 'citation'), 'orders')
})
