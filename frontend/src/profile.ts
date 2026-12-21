import type { components } from './api-schema'

type Schemas = components['schemas']
export type ProfileFields = Schemas['ProfileFields']
export type Profile = Schemas['ProfileResponse']

export function confirmedChanges(current: ProfileFields, draft: ProfileFields): ProfileFields {
  const changes: ProfileFields = {}
  if (draft.age_band !== undefined && (current.age_band ?? null) !== draft.age_band) {
    changes.age_band = draft.age_band
  }
  if (draft.allergy_status !== undefined && (current.allergy_status ?? null) !== draft.allergy_status) {
    changes.allergy_status = draft.allergy_status
  }
  return changes
}
