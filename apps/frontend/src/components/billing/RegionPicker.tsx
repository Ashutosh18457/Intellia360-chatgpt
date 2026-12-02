"use client";

/**
 * Country and currency. The buyer chooses the country themselves (nothing is
 * guessed); it decides which currencies are on offer — India: INR only;
 * elsewhere the local currency when priced, and USD. The API enforces the
 * same rule at checkout.
 */
import React from "react";
import { CURRENCIES } from "@intellia360/shared/billing/currencies";
import CountryPicker from "./CountryPicker";

interface RegionPickerProps {
  country: string | null;
  currency: string | null;
  allowedCurrencies: string[];
  onCountryChange: (country: string) => void;
  onCurrencyChange: (currency: string) => void;
  disabled?: boolean;
  idPrefix?: string;
}

export default function RegionPicker({
  country,
  currency,
  allowedCurrencies,
  onCountryChange,
  onCurrencyChange,
  disabled,
  idPrefix = "billing",
}: RegionPickerProps) {
  return (
    <div className="billing-region">
      <CountryPicker value={country} onChange={onCountryChange} disabled={disabled} label="Your country" />

      <label className="billing-region-field" htmlFor={`${idPrefix}-currency`}>
        <span>Currency</span>
        <select
          id={`${idPrefix}-currency`}
          value={currency ?? ""}
          disabled={disabled || !country || allowedCurrencies.length < 2}
          onChange={(e) => onCurrencyChange(e.target.value)}
        >
          {!country && <option value="">Choose your country first</option>}
          {country && allowedCurrencies.length === 0 && <option value="">Not available</option>}
          {allowedCurrencies.map((code) => (
            <option key={code} value={code}>
              {code} — {CURRENCIES[code]?.name ?? code}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}
