import { onScopeDispose, ref } from 'vue'

export function useCompactLayout(maxWidth: number) {
  const query = window.matchMedia?.(`(max-width: ${maxWidth}px)`)
  const compact = ref(query?.matches ?? false)
  function update(event: MediaQueryListEvent) {
    compact.value = event.matches
  }
  query?.addEventListener('change', update)
  onScopeDispose(() => query?.removeEventListener('change', update))
  return compact
}
