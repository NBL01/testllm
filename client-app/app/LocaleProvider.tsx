"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  isLocale,
  LOCALE_STORAGE_KEY,
  setActiveLocale,
  translate,
  type Locale,
  type TranslationKey
} from "@/lib/i18n";

export type LocaleContextValue = {
  locale: Locale;
  setLocale: (next: Locale) => void;
  t: (key: TranslationKey, vars?: Record<string, string | number>) => string;
};

const defaultContextValue: LocaleContextValue = {
  locale: "en",
  setLocale: () => {},
  t: (key, vars) => translate("en", key, vars)
};

// Guard for lightweight unit-test hook harnesses that mock only useState/useRef/useEffect.
const LocaleContext = typeof createContext === "function"
  ? createContext<LocaleContextValue>(defaultContextValue)
  : null;

export function LocaleProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>("en");

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(LOCALE_STORAGE_KEY);
      if (isLocale(stored)) {
        setActiveLocale(stored);
        setLocaleState(stored);
        document.documentElement.lang = stored;
      }
    } catch {
      // Ignore storage access errors in restricted browser contexts.
    }
  }, []);

  function setLocale(next: Locale) {
    setActiveLocale(next);
    setLocaleState(next);
    try {
      window.localStorage.setItem(LOCALE_STORAGE_KEY, next);
    } catch {
      // Ignore storage access errors in restricted browser contexts.
    }
    if (typeof document !== "undefined") {
      document.documentElement.lang = next;
    }
  }

  const value: LocaleContextValue = {
    locale,
    setLocale,
    t: (key, vars) => translate(locale, key, vars)
  };

  if (!LocaleContext) return <>{children}</>;
  return <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>;
}

export function useLocale(): LocaleContextValue {
  if (!LocaleContext || typeof useContext !== "function") {
    return defaultContextValue;
  }
  return useContext(LocaleContext);
}

const NAV: [href: string, key: TranslationKey][] = [
  ["/jobs", "nav.jobs"], ["/tests", "nav.tests"], ["/compare", "nav.compare"], ["/advisor", "nav.advisor"], ["/connect", "nav.connect"], ["/jobs/new", "nav.newJob"]
];

export function Topbar() {
  const path = (usePathname() ?? "").replace(/\/$/, "");
  const current = path.replace(/\/detail$/, "");
  const { locale, setLocale, t } = useLocale();
  return (
    <header className="topbar">
      <div className="topbar-inner">
        <Link href="/jobs" className="brand">
          <span className="brand-mark" aria-hidden="true" />
          {t("brand.name")}
        </Link>
        <div className="topbar-right">
          <nav aria-label={t("nav.primary")} className="topbar-nav">
            {NAV.map(([href, key]) => <Link key={href} href={href} aria-current={current === href ? "page" : undefined}>{t(key)}</Link>)}
          </nav>
          <div className="locale-switch" role="group" aria-label="Language">
            <button
              type="button"
              className="locale-btn"
              aria-pressed={locale === "en"}
              onClick={() => setLocale("en")}
            >
              EN
            </button>
            <button
              type="button"
              className="locale-btn"
              aria-pressed={locale === "ru"}
              onClick={() => setLocale("ru")}
            >
              RU
            </button>
          </div>
        </div>
      </div>
    </header>
  );
}
