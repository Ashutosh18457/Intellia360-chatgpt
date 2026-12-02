"use client";

/**
 * Searchable country picker. Nothing is pre-selected or guessed: the buyer
 * types or scrolls to their own country. Common countries are listed first.
 * Keyboard: type to filter, ↑/↓ to move, Enter to choose, Esc to close.
 */
import React, { useId, useMemo, useRef, useState } from "react";
import { COUNTRIES, POPULAR_COUNTRIES, getCountry, searchCountries, type CountryInfo } from "@intellia360/shared/billing/countries";

interface CountryPickerProps {
  value: string | null;
  onChange: (country: string) => void;
  disabled?: boolean;
  label?: string;
  placeholder?: string;
}

export default function CountryPicker({
  value,
  onChange,
  disabled,
  label = "Country",
  placeholder = "Type to search your country…",
}: CountryPickerProps) {
  const id = useId();
  const listId = `${id}-list`;
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const selected = getCountry(value);

  const options = useMemo<CountryInfo[]>(() => {
    if (query.trim()) return searchCountries(query);
    const popular = POPULAR_COUNTRIES.map((c) => getCountry(c)!).filter(Boolean);
    return [...popular, ...COUNTRIES.filter((c) => !POPULAR_COUNTRIES.includes(c.code))];
  }, [query]);

  const choose = (country: CountryInfo) => {
    onChange(country.code);
    setQuery("");
    setOpen(false);
    inputRef.current?.blur();
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((i) => Math.min(i + 1, options.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (e.key === "Enter") {
      if (open && options[active]) {
        e.preventDefault();
        choose(options[active]);
      }
    } else if (e.key === "Escape") {
      setOpen(false);
      setQuery("");
    }
  };

  return (
    <div className="billing-region-field billing-country">
      <label htmlFor={`${id}-input`}>{label}</label>
      <div className="billing-country-box">
        <input
          ref={inputRef}
          id={`${id}-input`}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && options[active] ? `${id}-opt-${options[active].code}` : undefined}
          autoComplete="off"
          disabled={disabled}
          placeholder={selected ? selected.name : placeholder}
          value={open ? query : selected?.name ?? ""}
          onFocus={() => {
            setOpen(true);
            setActive(0);
          }}
          onBlur={() => setTimeout(() => setOpen(false), 120)}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
        />
        <span className="billing-country-caret" aria-hidden="true">⌄</span>
      </div>
      {open && (
        <ul id={listId} role="listbox" className="billing-country-list" aria-label={label}>
          {options.length === 0 && <li className="billing-country-empty">No country matches “{query}”.</li>}
          {options.map((c, i) => (
            <li
              key={c.code}
              id={`${id}-opt-${c.code}`}
              role="option"
              aria-selected={c.code === value}
              className={`billing-country-option${i === active ? " is-active" : ""}${c.code === value ? " is-selected" : ""}${
                !query && i === POPULAR_COUNTRIES.length - 1 ? " is-last-popular" : ""
              }`}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(c);
              }}
              onMouseEnter={() => setActive(i)}
            >
              <span>{c.name}</span>
              <small>{c.code}</small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
