import {useEffect} from "react";

/** Guard in-app links and browser unload without persisting the edited form. */
export function useUnsavedNavigation(dirty: boolean, message: string) {
  useEffect(() => {
    if (!dirty) return;
    const protectWorkspaceNavigation = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      const link = target.closest<HTMLAnchorElement>("a[href]");
      if (!link || link.hasAttribute("download") || (link.target && link.target !== "_self")) return;
      const destination = new URL(link.href);
      const current = window.location;
      if (destination.origin !== current.origin) return;
      if (destination.pathname === current.pathname && destination.search === current.search) return;
      if (window.confirm(message)) return;
      event.preventDefault();
      event.stopPropagation();
    };
    const protectReload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    document.addEventListener("click", protectWorkspaceNavigation, true);
    window.addEventListener("beforeunload", protectReload);
    return () => {
      document.removeEventListener("click", protectWorkspaceNavigation, true);
      window.removeEventListener("beforeunload", protectReload);
    };
  }, [dirty, message]);
}
