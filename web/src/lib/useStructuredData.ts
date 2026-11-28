import { useEffect } from 'react'

export function useStructuredData(data: Record<string, unknown> | null): void {
  const serialized = data === null ? null : JSON.stringify(data)
  useEffect(() => {
    if (serialized === null) return
    const script = document.createElement('script')
    script.type = 'application/ld+json'
    script.text = serialized
    document.head.append(script)
    return () => {
      script.remove()
    }
  }, [serialized])
}
