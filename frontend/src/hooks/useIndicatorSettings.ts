import { useCallback, useEffect, useState } from 'react'
import {
  IndicatorSetting,
  loadIndicatorSettings,
  saveIndicatorSettings,
  subscribeIndicatorSettings,
} from '../indicators'

export default function useIndicatorSettings() {
  const [settings, setSettings] = useState<IndicatorSetting[]>(loadIndicatorSettings)

  useEffect(() => subscribeIndicatorSettings(() => {
    setSettings(loadIndicatorSettings())
  }), [])

  const updateSettings = useCallback((next: IndicatorSetting[]) => {
    saveIndicatorSettings(next)
  }, [])

  return { settings, updateSettings }
}
