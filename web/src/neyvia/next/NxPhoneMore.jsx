import { BookOpen, FilePlus2, Images, MonitorSmartphone, Moon, PanelsTopLeft, Settings } from 'lucide-react';
import { Icon } from './nxPrimitives.jsx';
import { os } from './nxOsStore.js';
import { useGuest } from './NxOwnerOnly.jsx';

// The phone's fifth tab: what the other four do not have.
export function NxPhoneMore({ onAction }) {
  const guest = useGuest(); // the first three run or show the owner's work
  const row = (label, icon, run, marks = null) => <button onClick={run} {...marks}><Icon as={icon} /><span>{label}</span></button>;
  return <section className="nx-phone-more-page nx-scroll" aria-label="More">
    <header><h1>More</h1></header>
    <nav aria-label="More places">
      {guest ? null : row('Work on its own', Moon, () => os.showPane('mission', 'nightshift'), { 'data-nx-tour': 'away' })}
      {guest ? null : row('Outputs', Images, () => onAction('outputs'))}
      {guest ? null : row('Preview', PanelsTopLeft, () => os.showPane('preview', ''))}
      {row('Other PCs and phones', MonitorSmartphone, () => os.showPane('accounts', 'pcs'), { 'data-nx-tour': 'pcs' })}
      {row('Interactive guide', BookOpen, () => os.openGuide())}
      {guest ? null : row('File starters', FilePlus2, () => os.openOnboarding('done', 'starters'))}
      {row('Settings', Settings, () => onAction('settings'), { 'data-nx-open': 'settings' })}
    </nav>
  </section>;
}
