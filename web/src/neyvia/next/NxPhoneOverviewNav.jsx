import { Activity, Home, LayoutGrid, MessagesSquare, MoreHorizontal } from 'lucide-react';
import { Icon } from './nxPrimitives.jsx';

// The shell owns this bar once. Lists do not mount their own navigation. The same places as the sidebar, same words.
const TABS = [['home', 'Home', Home], ['chats', 'Chats', MessagesSquare], ['agents', 'Activity', Activity], ['apps', 'Apps', LayoutGrid], ['more', 'More', MoreHorizontal]];
const LESSON = { agents: 'agents', apps: 'search', more: 'more' };
export function NxPhoneOverviewNav({ active = 'home', onNavigate, needs = 0 }) {
  return <nav className="nx-phone-nav" aria-label="Main navigation">
    {TABS.map(([id, title, mark]) => <button key={id} type="button" data-nx-tour={LESSON[id]} aria-current={active === id ? 'page' : undefined} onClick={() => onNavigate(id)}>
      <span className="nx-phone-tab-icon"><Icon as={mark} size={21} />{id === 'agents' && needs > 0 ? <b aria-label={`${needs} need you`}>{needs}</b> : null}</span>
      <span>{title}</span>
    </button>)}
  </nav>;
}
