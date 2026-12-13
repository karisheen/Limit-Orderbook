/** Launch-scoped presentation policy, not a source capability or authorization. */
export const displayOnly: boolean = typeof document !== 'undefined' && document.documentElement.dataset.displayOnly === 'true';
