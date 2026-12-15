/* Selah recovery engine: bounded retries, cancellation and stable content identity. */
(function(root, factory){
  if(typeof module === 'object' && module.exports) module.exports=factory();
  else root.SelahRecovery=factory();
})(typeof globalThis!=='undefined'?globalThis:this, function(){
  'use strict';
  function sources(item){
    const now=Date.now(), seen=new Set();
    return [{url:item.url,type:item.type},...(item.fallbacks||[])].filter((s,index)=>{
      if(!s || !s.url || seen.has(s.url) || !['hls','mp4','audio','youtube','web'].includes(s.type)) return false;
      if(index && (!s.verifiedAt || now-Date.parse(s.verifiedAt)>7*86400000 || !Number.isFinite(Date.parse(s.verifiedAt))))return false;
      seen.add(s.url);return true;
    });
  }
  class Session {
    constructor(options){
      this.options=options;this.item=options.item;this.queue=sources(this.item);this.tried=new Set();
      this.live=this.item.contentKind!=='vod';this.position=0;this.duration=NaN;
      this.stopped=false;this.failures=0;this.cycles=0;this.refreshUsed=false;this.bindings=[];
      this.epoch=0;this.paused=false;this.timers=new Set();this.switching=false;
      this.online=()=>{
        if(this.stopped)return;
        if(this.exhausted){this.cycles=0;this.retry();}
        else if(!this.paused && Date.now()-this.lastProgress>10000)this.fail();
      };
      if(typeof window!=='undefined')window.addEventListener('online',this.online);
    }
    later(fn,ms){const id=setTimeout(()=>{this.timers.delete(id);if(!this.stopped)fn();},ms);this.timers.add(id);return id;}
    clearTimers(){for(const t of this.timers)clearTimeout(t);this.timers.clear();}
    detach(){this.clearTimers();for(const [p,event,fn] of this.bindings)p.off(event,fn);this.bindings=[];this.epoch++;}
    stop(){this.stopped=true;this.detach();if(typeof window!=='undefined')window.removeEventListener('online',this.online);}
    start(){this.advance();}
    advance(){
      if(this.stopped)return;
      const source=this.queue.find(s=>!this.tried.has(s.url));
      if(!source){this.recoverCatalogue();return;}
      this.detach();this.tried.add(source.url);this.current=source;this.paused=false;this.exhausted=false;this.switching=false;
      this.options.onSource(source,this.position,this);
    }
    async recoverCatalogue(){
      if(this.refreshUsed || !this.options.refresh){this.exhaust();return;}
      this.refreshUsed=true;const epoch=this.epoch;
      try{
        const fresh=await this.options.refresh(this.item);
        if(this.stopped || this.epoch!==epoch)return;
        if(fresh && fresh.sourceKey===this.item.sourceKey){
          for(const s of sources(fresh))if(!this.queue.some(old=>old.url===s.url))this.queue.push(s);
          if(this.queue.some(s=>!this.tried.has(s.url))){this.advance();return;}
        }
      }catch{}
      if(!this.stopped && this.epoch===epoch)this.exhaust();
    }
    exhaust(){
      this.exhausted=true;this.options.onStatus('La señal no está disponible. Se volverá a intentar.');
      // Do not loop indefinitely or hammer an unavailable provider.
      if(this.cycles<2){const delay=[15000,45000][this.cycles++];this.later(()=>this.retry(),delay);}
      else this.options.onStatus('Sin conexión con esta fuente. Usá Reintentar o elegí otro contenido.');
    }
    retry(){if(this.stopped)return;this.detach();this.tried.clear();this.refreshUsed=false;this.failures=0;this.advance();}
    fail(){
      if(this.stopped || this.switching)return;
      this.switching=true;this.detach();
      this.options.onStatus('Reconectando…');
      const delay=Math.min(8000,1000*Math.pow(2,this.failures++));
      this.later(()=>this.advance(),delay);
    }
    attach(player){
      const epoch=this.epoch, active=()=>!this.stopped && this.epoch===epoch;
      this.lastProgress=Date.now();this.started=false;this.paused=false;
      const on=(event,fn)=>{const guarded=()=>{if(active())fn();};player.on(event,guarded);this.bindings.push([player,event,guarded]);};
      on('error',()=>this.fail());
      on('playing',()=>{this.started=true;this.paused=false;this.lastProgress=Date.now();this.options.onStatus('');});
      on('timeupdate',()=>{
        const pos=player.currentTime();
        if(Number.isFinite(pos) && pos!==this.previousTime){this.previousTime=pos;this.lastProgress=Date.now();}
        if(!this.live && Number.isFinite(pos))this.position=pos;
      });
      on('pause',()=>{this.paused=true;});
      on('play',()=>{this.paused=false;this.lastProgress=Date.now();});
      on('seeking',()=>{this.lastProgress=Date.now();});
      on('seeked',()=>{this.lastProgress=Date.now();});
      on('ended',()=>{this.paused=true;});
      on('loadedmetadata',()=>{
        const duration=player.duration();
        if(!this.live && this.position>0 && Number.isFinite(duration)){
          const compatible=!Number.isFinite(this.duration) || Math.abs(this.duration-duration)<Math.max(30,this.duration*.05);
          if(compatible && this.position<duration-2)try{player.currentTime(this.position);}catch{}
        }
        if(!this.live && Number.isFinite(duration))this.duration=duration;
      });
      const watchdog=()=>{
        if(!active())return;
        const visible=typeof document==='undefined'||document.visibilityState!=='hidden';
        const online=typeof navigator==='undefined'||navigator.onLine!==false;
        if(visible && online && !this.paused && Date.now()-this.lastProgress>(this.started?30000:40000)){this.fail();return;}
        if(!online)this.options.onStatus('Sin Internet. La reproducción se reintentará al volver la conexión.');
        this.later(watchdog,5000);
      };
      this.later(watchdog,5000);
    }
    autoplayError(error){
      if(error && error.name==='NotAllowedError'){
        this.paused=true;this.options.onStatus('Presioná reproducir para continuar.');
      }else if(!error || error.name!=='AbortError')this.fail();
    }
  }
  return {Session,sources};
});
