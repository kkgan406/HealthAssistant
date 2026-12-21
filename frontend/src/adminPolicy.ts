import type { components } from './api-schema'

type Schemas = components['schemas']
export type PublicationAction = Schemas['PublicationRequest']['action']
export type VersionState = Pick<Schemas['KnowledgeVersion'], 'document_id' | 'status' | 'superseded_by'>

export function publicationRequest(
  version: VersionState,
  action: PublicationAction,
  activeId: string | null,
  blocked: boolean,
): Schemas['PublicationRequest'] | null {
  if (action === 'review') return version.status === 'draft' ? { action } : null
  if (action === 'withdraw') {
    return version.status === 'published' || (version.status === 'withdrawn' && version.superseded_by)
      ? { action } : null
  }
  if (blocked) return null
  if (action === 'publish' && version.status === 'reviewed' && activeId !== version.document_id) {
    return { action, expected_published_id: activeId }
  }
  if (action === 'rollback' && version.status === 'withdrawn' && activeId && version.superseded_by === activeId) {
    return { action, expected_published_id: activeId }
  }
  return null
}
