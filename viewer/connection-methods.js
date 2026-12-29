// Bundled into app.js for the three-asset public viewer.
const RemmieConnections = (() => {
  const names = Object.freeze({direct:'Existing connection', 'https-poll':'HTTPS polling',
    'https-long-poll':'HTTPS long polling', 'https-sse':'HTTPS event stream', websocket:'WebSocket',
    'turn-tls':'TURN/TLS', 'turn-tcp':'TURN/TCP'});
  const alternativeOrder = ['https-poll','https-long-poll','https-sse','websocket','turn-tls','turn-tcp'];
  const token = () => crypto.randomUUID().replaceAll('-', '');

  function endpoint(server, password) {
    const url = new URL(server);
    if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && ['localhost','127.0.0.1'].includes(url.hostname))) || url.username || url.password)
      throw Error('Use the existing trusted HTTPS server address.');
    url.pathname='/api/relay/remmie-local-connection-v1/';url.search='';url.hash='';
    return {url:url.href, password, key:null, expires:0};
  }

  class Plan {
    constructor(selection, server, password) {
      this.relay = endpoint(server,password);
      this.methods = selection === 'auto' ? [...alternativeOrder,'direct'] : selection === 'direct' ? ['direct'] : [selection,'direct'];
      if (!this.methods.every(m => names[m])) throw Error('Unknown connection method');
      this.index = 0; this.attempts = []; this.connected = false;
    }
    current() { return this.methods[this.index]; }
    next() { if (this.index + 1 >= this.methods.length) return false; this.index++; return true; }
    record(id, method, stage, httpStatus) {
      this.attempts = this.attempts.filter(row => row.id !== id);
      this.attempts.push({id, method, stage, ...(Number.isInteger(httpStatus) ? {httpStatus} : {})});
      this.attempts = this.attempts.slice(-32);
    }
  }

  function timeoutSignal(parent, milliseconds=30000) {
    const controller = new AbortController();
    const cancel = () => controller.abort(parent.reason);
    if (parent?.aborted) cancel(); else parent?.addEventListener('abort',cancel,{once:true});
    const timer = setTimeout(() => controller.abort(new DOMException('Connection method timed out','TimeoutError')), milliseconds);
    return {signal:controller.signal, close(){clearTimeout(timer);parent?.removeEventListener('abort',cancel);}};
  }

  class Method {
    constructor(method, relay) {
      if (!names[method]) throw Error('Unknown connection method');
      this.method=method; this.relay=relay; this.id=token(); this.cancelKey=token(); this.offered=false;
    }
    async rpc(operation, payload={}, parent) {
      if (!this.relay) throw Error('Server is not configured');
      const deadline=timeoutSignal(parent);
      try {
        deadline.signal.throwIfAborted();
        if(!this.relay.key || this.relay.expires < Date.now()) {
          const auth=await this.post('authorize',{password:this.relay.password},deadline.signal);
          this.relay.key=auth.key;this.relay.expires=Date.now()+(auth.expiresIn-5)*1000;
        }
        const value={key:this.relay.key, method:this.method, operation, payload, attempt:this.id};
        let result;
        if (this.method==='websocket') result=await this.socket(value,deadline.signal);
        else {
          const created=await this.post('requests',value,deadline.signal);
          if (this.method==='turn-tls'||this.method==='turn-tcp') result=created;
          else if(this.method==='https-sse') result=await this.events(created.id,deadline.signal);
          else {
            do {
              result=await this.post('poll',{key:this.relay.key,id:created.id},deadline.signal);
              if(result.pending) await new Promise((resolve,reject)=>{
                const cancelled=()=>{clearTimeout(timer);reject(deadline.signal.reason);};
                const timer=setTimeout(()=>{deadline.signal.removeEventListener('abort',cancelled);resolve();},250);
                if(deadline.signal.aborted)cancelled();else deadline.signal.addEventListener('abort',cancelled,{once:true});
              });
            } while(result.pending);
          }
        }
        if(!result||!Number.isInteger(result.status)||typeof result.body!=='object'||result.body===null)
          throw Error('Invalid relay response');
        if(result.status!==200)throw Object.assign(Error(result.body.error||'Relay exchange failed'),{status:result.status});
        return result.body;
      } finally {deadline.close();}
    }
    async post(path,value,signal,raw=false) {
      const response=await fetch(new URL(path,this.relay.url),{method:'POST',headers:{'Content-Type':'text/plain;charset=UTF-8'},
        body:JSON.stringify(value),signal,credentials:'omit',redirect:'error',cache:'no-store'});
      if(!response.ok){const error=await response.json().catch(()=>({}));throw Object.assign(Error(error.error||'Relay request failed'),{status:response.status});}
      return raw?response:response.json();
    }
    async events(id,signal) {
      const response=await this.post('events',{key:this.relay.key,id},signal,true);
      if(!response.headers.get('content-type')?.startsWith('text/event-stream'))throw Error('Event stream was not accepted');
      const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='';
      try {
        while(true){
          const {value,done}=await reader.read();if(done)throw Error('Event stream ended before an answer');
          buffer+=decoder.decode(value,{stream:true}).replaceAll('\r\n','\n');
          if(buffer.length>65536)throw Error('Relay response is too large');
          let end;
          while((end=buffer.indexOf('\n\n'))>=0){
            const event=buffer.slice(0,end);buffer=buffer.slice(end+2);
            const data=event.split('\n').filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trimStart()).join('\n');
            if(data)return JSON.parse(data);
          }
        }
      } finally {await reader.cancel().catch(()=>{});}
    }
    socket(value,signal) {
      const url=new URL('ws',this.relay.url);url.protocol=url.protocol==='https:'?'wss:':'ws:';
      return new Promise((resolve,reject)=>{
        const socket=new WebSocket(url);let settled=false;
        function finish(error,result){if(settled)return;settled=true;signal.removeEventListener('abort',cancel);socket.close();error?reject(error):resolve(result);}
        const cancel=()=>finish(signal.reason||Error('Connection cancelled'));
        socket.addEventListener('open',()=>{if(!settled)socket.send(JSON.stringify(value));});
        socket.addEventListener('message',event=>{try{finish(null,JSON.parse(event.data));}catch{finish(Error('Invalid relay response'));}});
        socket.addEventListener('error',()=>finish(Error('WebSocket connection failed')));
        socket.addEventListener('close',()=>finish(Error('WebSocket closed before an answer')));
        if(signal.aborted)cancel();else signal.addEventListener('abort',cancel,{once:true});
      });
    }
    async cleanup() {
      if(!this.offered || this.method==='direct')return;
      const cleanup=new Method('https-poll',this.relay);cleanup.id=this.id;
      const deadline=timeoutSignal(null,4000);
      try{await cleanup.rpc('cancel',{cancelKey:this.cancelKey},deadline.signal);}catch{}finally{deadline.close();}
    }
  }
  return {names, alternativeOrder, endpoint, Plan, Method};
})();
