[Reading 13 lines from start (total: 13 lines, 0 remaining)]

from pathlib import Path
p=Path(r"C:\Users\SUPER BRANDS LAPTOP\OneDrive\Desktop\Projects\NEXAFAB-SyncCore\frontend\src\App.tsx")
s=p.read_text(encoding="utf-8")
marker='''      <div className="metric-grid">
        {["queued","processing","completed","retrying","dead_letter","publish_failed"].map'''
insert='''      <div className="table-scroll"><table><thead><tr><th>RabbitMQ queue</th><th>Ready messages</th><th>Consumers</th></tr></thead><tbody>
        {(eventSummary?.queue_metrics || []).map((queue: any) => <tr key={queue.name}><td><strong>{queue.name}</strong></td><td>{queue.messages_ready}</td><td>{queue.consumers}</td></tr>)}
      </tbody></table></div>
      <div className="metric-grid">
        {["queued","processing","completed","retrying","dead_letter","publish_failed"].map'''
if marker not in s: raise SystemExit("UI queue metrics insertion point missing")
p.write_text(s.replace(marker,insert,1),encoding="utf-8")
print("Live RabbitMQ queue metrics added to Event Processing.")
