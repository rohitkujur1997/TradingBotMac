const twoDigits = (value:number) => String(value).padStart(2,'0')
const hours = Array.from({length:24}, (_, index)=>twoDigits(index))
const minutes = Array.from({length:60}, (_, index)=>twoDigits(index))

export function IstDateTime({label,value,onChange}:{
  label:string;value:string;onChange:(value:string)=>void
}) {
  const [date='',time='00:00']=value.split('T')
  const [hour,minute]=time.split(':')
  return <fieldset className="ist-date-time">
    <legend>{label} (IST)</legend>
    <input type="date" aria-label={label+' date (IST)'} value={date}
      onChange={event=>onChange(event.target.value?event.target.value+'T'+time:'')}/>
    <div className="ist-clock">
      <label>Hour (24h)<select value={hour} disabled={!date} aria-label={label+' hour (24-hour IST)'}
        onChange={event=>onChange(date+'T'+event.target.value+':'+minute)}>
        {hours.map(value=><option key={value}>{value}</option>)}
      </select></label>
      <label>Minute<select value={minute} disabled={!date} aria-label={label+' minute'}
        onChange={event=>onChange(date+'T'+hour+':'+event.target.value)}>
        {minutes.map(value=><option key={value}>{value}</option>)}
      </select></label>
    </div>
  </fieldset>
}
