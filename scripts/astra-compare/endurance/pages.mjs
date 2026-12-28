// Forensic check only. A matching digest covers the complete provider event,
// even though only its first 500 characters appear in the saved excerpt.
import {createHash} from 'node:crypto'
const hash=text=>createHash('sha256').update(text).digest('hex')

function expected(meta,n){
  if(meta.id==='pressure'){
    const page=meta.deliveries[n-1]
    return [...page.events,JSON.stringify(page.payload)].join('\n')+'\n'
  }
  const lines=Array.from({length:180},(_,j)=>j+' '+hash(n+':'+j))
  return lines.join('\n')+'\nend '+n+' '+((n*431+67)%997)+'\n'
}

export function inspectPages(meta,events){
  const count=meta.id==='context'?8:11
  const byDigest=new Map(Array.from({length:count},(_,i)=>[hash(expected(meta,i+1)),i+1]))
  const full=[],compactionsAfter=[]
  const hasItems=events.some(e=>e.type==='contextCompaction')
  for(const event of events){
    if(event.type==='commandExecution'&&event.exit===0&&byDigest.has(event.digest))full.push(byDigest.get(event.digest))
    if(hasItems?event.type==='contextCompaction':event.event==='thread/compacted')compactionsAfter.push(full.length)
  }
  return {expected:count,full,compactionsAfter}
}
