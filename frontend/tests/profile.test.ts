import assert from 'node:assert/strict'
import { test } from 'node:test'
import { confirmedChanges } from '../src/profile.ts'

test('FR-08 / T18 · only changed fields are sent, with null reserved for clearing', () => {
  assert.deepEqual(confirmedChanges({ age_band: '18_64', allergy_status: 'reported' }, {
    age_band: null, allergy_status: 'unknown',
  }), { age_band: null, allergy_status: 'unknown' })
  assert.deepEqual(confirmedChanges({}, { age_band: null, allergy_status: null }), {})
  assert.deepEqual(confirmedChanges({ age_band: '18_64', allergy_status: 'reported' }, {
    allergy_status: 'unknown',
  }), { allergy_status: 'unknown' })
})
