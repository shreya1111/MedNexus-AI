import { describe, expect, it } from 'vitest'
import { validatePassword, validateUpload } from './validation'

const file = (name: string, size = 10) => new File([new Uint8Array(size)], name)

describe('validatePassword', () => {
  it.each([
    ['short1', 'at least 8'],
    ['onlyletters', 'letter and one digit'],
    ['123456789', 'letter and one digit'],
    ['a1'.repeat(40), 'at most 72'],
  ])('rejects %s', (password, message) => {
    expect(validatePassword(password)).toContain(message)
  })

  it('accepts a password that satisfies the backend policy', () => {
    expect(validatePassword('Str0ngPassw0rd')).toBeNull()
  })
})

describe('validateUpload', () => {
  it('accepts the supported extensions regardless of MIME type', () => {
    expect(validateUpload(file('notes.md'))).toBeNull() // browsers often report no MIME type for .md
    expect(validateUpload(file('Report.PDF'))).toBeNull()
    expect(validateUpload(file('a.txt'))).toBeNull()
  })

  it('rejects formats the pipeline cannot read', () => {
    expect(validateUpload(file('a.docx'))).toMatch(/PDF, TXT, MD/)
    expect(validateUpload(file('a.exe'))).not.toBeNull()
  })

  it('applies a per-page allow-list', () => {
    expect(validateUpload(file('a.md'), ['.pdf', '.txt'])).not.toBeNull()
  })

  it('rejects empty and oversized files', () => {
    expect(validateUpload(file('a.txt', 0))).toMatch(/empty/)
    expect(validateUpload(file('a.txt', 10 * 1024 * 1024 + 1))).toMatch(/10MB/)
  })
})
