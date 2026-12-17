import { useEffect, useMemo, useRef, useState } from 'react';
import { MapPin, X } from 'lucide-react';
import { searchIndianStations, type IndiaRailDataset } from '../../data/indiaRailData';

interface StationPickerProps {
  id: string;
  label: string;
  value: string;
  placeholder: string;
  dataset: IndiaRailDataset | null;
  onChange: (code: string) => void;
}

export function StationPicker({
  id,
  label,
  value,
  placeholder,
  dataset,
  onChange,
}: StationPickerProps) {
  const [query, setQuery] = useState(value);
  const [isOpen, setIsOpen] = useState(false);
  const [isTyping, setIsTyping] = useState(false);
  const wrapperRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setIsTyping(false);
    if (!dataset) {
      setQuery(value);
      return;
    }
    const found = dataset.byCode.get(value.trim().toUpperCase());
    setQuery(found ? `${found.c} — ${found.n}` : value);
  }, [value, dataset]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const suggestions = useMemo(() => {
    if (!dataset) return [];
    const token = isTyping ? query : '';
    return searchIndianStations(dataset, token, 16);
  }, [dataset, query, isTyping]);

  return (
    <div ref={wrapperRef} className="relative">
      <label htmlFor={id} className="block text-xs font-semibold text-slate-700 mb-1.5">
        {label}
      </label>
      <div className="relative">
        <MapPin className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
        <input
          id={id}
          type="text"
          value={query}
          onFocus={(e) => {
            setIsOpen(true);
            e.target.select();
          }}
          onChange={(e) => {
            setQuery(e.target.value);
            setIsTyping(true);
            setIsOpen(true);
          }}
          placeholder={placeholder}
          autoComplete="off"
          className="w-full pl-9 pr-8 py-2.5 text-sm rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-slate-900/15 focus:border-slate-500"
        />
        {query && (
          <button
            type="button"
            aria-label={`Clear ${label}`}
            onClick={() => {
              setQuery('');
              setIsTyping(true);
              setIsOpen(true);
            }}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {isOpen && suggestions.length > 0 && (
        <ul
          role="listbox"
          className="absolute z-40 mt-1 w-full max-h-60 overflow-y-auto rounded-xl border border-slate-200 bg-white shadow-lg divide-y divide-slate-100"
        >
          {suggestions.map((st) => (
            <li key={st.c}>
              <button
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                  onChange(st.c);
                  setQuery(`${st.c} — ${st.n}`);
                  setIsTyping(false);
                  setIsOpen(false);
                }}
                onClick={() => {
                  onChange(st.c);
                  setQuery(`${st.c} — ${st.n}`);
                  setIsTyping(false);
                  setIsOpen(false);
                }}
                className="w-full px-3 py-2 text-left hover:bg-slate-50 flex items-center justify-between gap-2 cursor-pointer"
              >
                <div>
                  <span className="text-xs font-bold text-slate-900 mr-1.5">{st.c}</span>
                  <span className="text-xs text-slate-700">{st.n}</span>
                </div>
                {st.s && <span className="text-[10px] text-slate-400 shrink-0">{st.s}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
