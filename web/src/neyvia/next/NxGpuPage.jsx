import { Cpu } from "lucide-react";
import { Empty } from "./NxPage.jsx";
import { GpuQueue, GpuSetup } from './NxWorkParts.jsx';

/** The one GPU chats share: who has it, who waits, and where the lock they take turns through lives. */
export function NxGpuPage({ data, titles, now, onChanged }) {
  return <>
    {data?.gpu ? <GpuQueue gpu={data.gpu} titles={titles} now={now} /> : <Empty icon={Cpu} title="No GPU queue yet" line="Chats that share this PC's GPU can take turns through one lock. Choose its folder to see who has it." />}
    <GpuSetup onSaved={onChanged} />
  </>;
}
