export { cn } from "cn"

/** Leaves the app for another site, such as Google's sign-in page. Tests mock it. */
export function leaveTo(url: string): void {
  window.location.assign(url)
}
