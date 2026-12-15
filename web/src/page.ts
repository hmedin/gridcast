/** Which page this is: the main scorecard page or /explore (ERCOT and grid data). */
export type Page = 'main' | 'explore'
export const PAGE: Page = window.location.pathname.replace(/\/+$/, '').endsWith('/explore') ? 'explore' : 'main'
