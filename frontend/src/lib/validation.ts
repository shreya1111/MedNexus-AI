/** Client-side checks that mirror the backend rules, so users get instant feedback. */

/** Upload formats the backend can process (extension-based; MIME types are unreliable, e.g. for .md). */
export const ALLOWED_UPLOAD_EXTENSIONS = ['.pdf', '.txt', '.md'] as const
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024

/** Returns an error message, or null if the password satisfies the backend policy. */
export function validatePassword(password: string): string | null {
  if (password.length < 8) return 'Password must be at least 8 characters'
  if (new TextEncoder().encode(password).length > 72) return 'Password must be at most 72 bytes'
  if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) {
    return 'Password must contain at least one letter and one digit'
  }
  return null
}

/** Returns an error message, or null if the file may be uploaded. */
export function validateUpload(file: File, allowed: readonly string[] = ALLOWED_UPLOAD_EXTENSIONS): string | null {
  const name = file.name.toLowerCase()
  if (!allowed.some((ext) => name.endsWith(ext))) {
    return `Please upload a ${allowed.map((e) => e.slice(1).toUpperCase()).join(', ')} file`
  }
  if (file.size === 0) return 'The file is empty'
  if (file.size > MAX_UPLOAD_BYTES) return 'File size must be less than 10MB'
  return null
}
