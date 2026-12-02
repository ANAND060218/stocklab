import { useState } from 'react'
import { Eye, EyeOff, Plus, X } from 'lucide-react'
import {
  IndicatorSetting,
  INDICATOR_PRESETS,
  INDICATOR_TYPES,
  indicatorDisplayName,
} from '../indicators'

interface IndicatorSettingsToolbarProps {
  settings: IndicatorSetting[]
  onChange: (settings: IndicatorSetting[]) => void
}

export default function IndicatorSettingsToolbar({
  settings,
  onChange,
}: IndicatorSettingsToolbarProps) {
  const [selectedPreset, setSelectedPreset] = useState('')

  const addPreset = () => {
    const presetIndex = Number(selectedPreset)
    const preset = INDICATOR_PRESETS[presetIndex]
    if (!preset) return
    onChange([
      ...settings,
      { ...preset, id: `${preset.id}-${Date.now()}-${settings.length}` },
    ])
    setSelectedPreset('')
  }

  return (
    <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-1 text-xs font-semibold text-slate-300">Chart indicators</span>
        <select
          aria-label="Select an indicator to add"
          value={selectedPreset}
          onChange={(event) => setSelectedPreset(event.target.value)}
          className="min-w-56 rounded border border-slate-700 bg-slate-800 px-2 py-1.5 text-xs text-slate-200"
        >
          <option value="">Add an indicator…</option>
          {INDICATOR_PRESETS.map((preset, index) => {
            const category = INDICATOR_TYPES.find((item) => item.type === preset.type)?.category
            return (
              <option key={`${preset.id}-${index}`} value={index}>
                {category ? `${category} · ` : ''}{indicatorDisplayName(preset)}
              </option>
            )
          })}
        </select>
        <button
          type="button"
          onClick={addPreset}
          disabled={!selectedPreset}
          className="inline-flex items-center gap-1 rounded bg-indigo-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Plus size={13} /> Add
        </button>
        <span className="text-[11px] text-slate-500">Shared with other candlestick charts</span>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {settings.map((setting) => (
          <span
            key={setting.id}
            className={`inline-flex max-w-full items-center gap-1 rounded border px-1.5 py-1 text-[11px] ${
              setting.enabled
                ? 'border-slate-700 bg-slate-800 text-slate-200'
                : 'border-slate-800 bg-transparent text-slate-500'
            }`}
          >
            <button
              type="button"
              aria-label={`${setting.enabled ? 'Disable' : 'Enable'} ${indicatorDisplayName(setting)}`}
              onClick={() => onChange(settings.map((item) => (
                item.id === setting.id ? { ...item, enabled: !item.enabled } : item
              )))}
              className="inline-flex min-w-0 items-center gap-1"
            >
              {setting.enabled ? <Eye size={12} /> : <EyeOff size={12} />}
              <span className="truncate">{indicatorDisplayName(setting)}</span>
            </button>
            <button
              type="button"
              aria-label={`Remove ${indicatorDisplayName(setting)}`}
              onClick={() => onChange(settings.filter((item) => item.id !== setting.id))}
              className="rounded p-0.5 text-slate-500 hover:bg-slate-700 hover:text-white"
            >
              <X size={12} />
            </button>
          </span>
        ))}
        {!settings.length && <span className="text-[11px] text-slate-500">No indicators selected.</span>}
      </div>
    </div>
  )
}
