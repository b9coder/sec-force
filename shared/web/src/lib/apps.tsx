import * as React from "react";
import { Link, type LinkProps } from "react-router-dom";

/**
 * SecForce is two web apps: the analyst app (chat, intelligence, investigations, plans, jobs) and the admin portal
 * (everything under /admin). Each app calls `configureApps` once; `AppLink` and `appHref` then link within the
 * current app with the router and to the other app with a full URL.
 */
export type AppName = "chat" | "admin";

const defaultUrl = (port: number) =>
  typeof window !== "undefined" && window.location?.hostname ? `${window.location.protocol}//${window.location.hostname}:${port}` : "";

const config: { current: AppName; chatUrl: string; adminUrl: string } = {
  current: "chat",
  chatUrl: (import.meta.env.VITE_CHAT_URL as string | undefined) ?? defaultUrl(8080),
  adminUrl: (import.meta.env.VITE_ADMIN_URL as string | undefined) ?? defaultUrl(8081),
};

export function configureApps(c: Partial<typeof config>) {
  Object.assign(config, c);
}

export function appOf(path: string): AppName {
  return path === "/admin" || path.startsWith("/admin/") || path.startsWith("/admin?") ? "admin" : "chat";
}

/** The address of `path`: unchanged inside the current app, absolute in the other one. */
export function appHref(path: string): string {
  const app = appOf(path);
  if (app === config.current) return path;
  return `${app === "admin" ? config.adminUrl : config.chatUrl}${path}`;
}

/** Full-page navigation to the other app (a seam for tests). */
export const external = {
  go(url: string) {
    window.location.replace(url);
  },
};

export function isExternal(path: string): boolean {
  return appOf(path) !== config.current;
}

/** A router link inside the current app, a plain link to the other app. */
export function AppLink({ to, children, ...rest }: Omit<LinkProps, "to"> & { to: string }) {
  if (!isExternal(to)) return <Link to={to} {...rest}>{children}</Link>;
  const { replace: _r, state: _s, relative: _rel, reloadDocument: _rd, preventScrollReset: _p, viewTransition: _v, ...anchor } = rest as any;
  return <a href={appHref(to)} {...anchor}>{children}</a>;
}
