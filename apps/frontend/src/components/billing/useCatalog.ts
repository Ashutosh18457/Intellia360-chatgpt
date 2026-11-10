"use client";

/**
 * The plans on sale and their prices for the country the buyer chose. Until a
 * country is chosen the catalog has the plans but no prices; nothing is
 * guessed. The choice is remembered in this browser for next time.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { BillingCatalog } from "@intellia360/shared/types/api/billing";
import { fetchCatalog, loadRegion, saveRegion, type ApiResult, type Region } from "@/lib/billing";

export function useCatalog() {
  const [catalog, setCatalog] = useState<BillingCatalog | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  // Only the latest request's answer is shown when choices change quickly.
  const request = useRef(0);

  const apply = useCallback((id: number, res: ApiResult<BillingCatalog>) => {
    if (id !== request.current) return;
    setLoading(false);
    if (!res.ok || !res.data) {
      setError(res.message);
      return;
    }
    setError("");
    setCatalog(res.data);
    if (res.data.country) saveRegion({ country: res.data.country, currency: res.data.currency });
  }, []);

  const load = useCallback(
    (region: Region | null) => {
      const id = ++request.current;
      void fetchCatalog(region?.country ?? null, region?.currency ?? null).then((res) => apply(id, res));
    },
    [apply]
  );

  useEffect(() => {
    const id = ++request.current;
    const region = loadRegion();
    void fetchCatalog(region?.country ?? null, region?.currency ?? null).then((res) => apply(id, res));
  }, [apply]);

  // Set once the buyer picks a country here: nothing else may replace it.
  const chosen = useRef(false);

  const setCountry = useCallback(
    (country: string) => {
      chosen.current = true;
      setLoading(true);
      load({ country, currency: null });
    },
    [load]
  );

  /**
   * The country saved on the account, for a browser that remembers none. It
   * arrives after the page opens, so it used to replace a country the buyer
   * had already picked; now it only fills in when they haven't.
   */
  const suggestCountry = useCallback(
    (country: string) => {
      if (chosen.current || loadRegion()) return;
      setLoading(true);
      load({ country, currency: null });
    },
    [load]
  );
  const setCurrency = useCallback(
    (currency: string) => {
      if (!catalog?.country) return;
      setLoading(true);
      load({ country: catalog.country, currency });
    },
    [catalog, load]
  );

  return { catalog, error, loading, setCountry, suggestCountry, setCurrency };
}
