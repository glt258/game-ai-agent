"use client";

import Link from "next/link";
import {usePathname} from "next/navigation";
import {useRef, useState} from "react";
import {CREATION_NAVIGATION, STUDIO_NAVIGATION_GROUPS} from "../../lib/ui-labels";
import {ThemeToggle} from "../theme/ThemeToggle";

const utilityLinks = STUDIO_NAVIGATION_GROUPS.flatMap<{href: string; label: string}>((group) => group.items);
const studioLinks = [...CREATION_NAVIGATION, ...utilityLinks];

export function StudioNavigation() {
  const pathname = usePathname();
  const [expanded, setExpanded] = useState(false);
  const moreButton = useRef<HTMLButtonElement>(null);
  const currentHref = studioLinks.find((item) => item.href === pathname)?.href
    ?? utilityLinks.find((item) => pathname.startsWith(`${item.href}/`))?.href
    ?? CREATION_NAVIGATION.find((item) => pathname.startsWith(`${item.href}/`))?.href;
  const currentInMore = utilityLinks.some((item) => item.href === currentHref);

  function renderLink(item: {href: string; label: string}) {
    return (
      <Link
        key={item.href}
        href={item.href}
        aria-current={currentHref === item.href ? "page" : undefined}
        onNavigate={() => setExpanded(false)}
      >
        {item.label}
      </Link>
    );
  }

  return (
    <nav className="sidebar-nav" aria-label="Studio 工作区" onKeyDown={(event) => {
      if (!expanded || event.key !== "Escape") return;
      event.stopPropagation();
      setExpanded(false);
      moreButton.current?.focus();
    }}>
      <div className="sidebar-nav-core">
        <p className="sidebar-label">创作</p>
        {CREATION_NAVIGATION.map(renderLink)}
        <button
          ref={moreButton}
          type="button"
          className={`sidebar-more${currentInMore ? " is-current" : ""}`}
          aria-expanded={expanded}
          aria-controls="studio-nav-utilities"
          onClick={() => setExpanded(!expanded)}
        >更多<span aria-hidden="true" /></button>
      </div>
      <div id="studio-nav-utilities" className="sidebar-nav-utilities" data-expanded={expanded}>
        {STUDIO_NAVIGATION_GROUPS.map((group) => (
          <div key={group.label} className="sidebar-nav-group">
            <p className="sidebar-label">{group.label}</p>
            {group.items.map(renderLink)}
          </div>
        ))}
        <div className="sidebar-theme-control"><ThemeToggle /></div>
      </div>
    </nav>
  );
}
