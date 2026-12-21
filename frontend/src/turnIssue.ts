import type { components } from './api-schema'

export type IssueCategory = components['schemas']['TurnIssue']['category']

export const ISSUE_CATEGORIES: Record<IssueCategory, string> = {
  reply: '回复内容',
  citation: '资料引用',
  orders: '订单结果',
  interface: '页面操作',
}

export function pendingIssueCategory(value: string, saved: IssueCategory | undefined): IssueCategory | null {
  return value !== saved && Object.hasOwn(ISSUE_CATEGORIES, value) ? value as IssueCategory : null
}
