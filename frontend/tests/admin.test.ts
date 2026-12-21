import assert from 'node:assert/strict'
import { test } from 'node:test'
import { publicationRequest } from '../src/adminPolicy.ts'

test('FR-09 / T21 · publishes only reviewed unblocked versions with explicit expected active ID', () => {
  const version = { document_id: 'new', status: 'reviewed', superseded_by: null } as const
  assert.deepEqual(publicationRequest(version, 'publish', null, false), {
    action: 'publish', expected_published_id: null,
  })
  assert.deepEqual(publicationRequest(version, 'publish', 'previous', false), {
    action: 'publish', expected_published_id: 'previous',
  })
  assert.equal(publicationRequest(version, 'publish', null, true), null)
  assert.equal(publicationRequest({ ...version, status: 'draft' }, 'publish', null, false), null)
})

test('FR-09 / T21 · rolls back only the version directly replaced by the active one', () => {
  const version = { document_id: 'old', status: 'withdrawn', superseded_by: 'current' } as const
  assert.deepEqual(publicationRequest(version, 'rollback', 'current', false), {
    action: 'rollback', expected_published_id: 'current',
  })
  assert.equal(publicationRequest(version, 'rollback', 'other', false), null)
  assert.equal(publicationRequest({ ...version, superseded_by: null }, 'rollback', 'current', false), null)
})
