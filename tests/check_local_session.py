"""Update 30 campaign integration check. Local clients only. Run python -B check_local_session.py."""
import ctypes as C, json, os, secrets, socket, struct, subprocess, sys, tempfile, time
from pathlib import Path
if not __debug__: raise RuntimeError("Run without -O")
ROOT=Path(__file__).resolve().parents[1]
BIN=Path(os.environ.get('RELAY_BIN',ROOT/'server/build')).absolute()
def test(probe=False):
    config=json.loads(Path('config.json').read_text())
    dll=C.CDLL(str(BIN/'GameNetworkingSockets.dll'))
    P,I,U=C.c_void_p,C.c_int,C.c_uint32
    def fn(name,ret,*args):
        f=getattr(dll,name)
        f.argtypes=args
        f.restype=ret
        return f
    err=C.create_string_buffer(1024)
    if not fn('GameNetworkingSockets_Init',C.c_bool,P,P)(None,err): raise RuntimeError(err.value)
    api=fn('SteamNetworkingSockets_LibV12',P)()
    def call(name,ret,*types):
        f=fn('SteamAPI_ISteamNetworkingSockets_'+name,ret,P,*types)
        return lambda *args:f(api,*args)
    connect=call('ConnectByIPAddress',U,P,I,P)
    send=call('SendMessageToConnection',I,U,P,U,I,P)
    recv=call('ReceiveMessagesOnConnection',I,U,P,I)
    pump=call('RunCallbacks',None)
    close=call('CloseConnection',C.c_bool,U,I,C.c_char_p,C.c_bool)
    free=fn('SteamAPI_SteamNetworkingMessage_t_Release',None,P)
    addr=struct.pack('<16sH',socket.inet_pton(socket.AF_INET6,'::ffff:127.0.0.1'),config['port'])
    handles={};ids={}; events=[]
    def tx(who,kind,data):
        msg=struct.pack('<HIQ',kind,14+len(data),int(time.monotonic()*1000))+data
        result=send(handles[who],msg,len(msg),0 if kind in (10,50) else 8,None)
        if result!=1: raise RuntimeError(('send',who,result))
    def wait(seconds,until=lambda:False):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            pump()
            for who,h in handles.items():
                p=P()
                while recv(h,C.byref(p),1)==1:
                    try:
                        size=I.from_address(p.value+C.sizeof(P)).value
                        if not 14<=size<=65536: raise RuntimeError(size)
                        msg=C.string_at(P.from_address(p.value).value,size)
                        kind,length,_=struct.unpack_from('<HIQ',msg)
                        assert length==size
                        events.append((who,kind,msg[14:]))
                    finally: free(p)
            if until():return
            time.sleep(.005)
    def join(name,count,host):
        events.clear()
        handles[name]=connect(addr,0,None)
        assert handles[name]
        tx(name,1,struct.pack('<64sI32s',name.encode(),17,config['password'].encode()))
        wait(3,lambda:any(a==name and k==2 for a,k,d in events))
        replies=[struct.unpack('<IIII',d) for a,k,d in events if a==name and k==2]
        print('accepted',name,replies,flush=True)
        assert len(replies)==1
        pid,n,limit,flags=replies[0]
        assert n==count and flags==(3 if host else 1)
        ids[name]=pid
    def leave(name):
        events.clear()
        assert close(handles.pop(name),0,b'test completed',False)
        wait(1,lambda:sum(k==4 for a,k,d in events)>=len(handles))
        assert {a for a,k,d in events if k==4 and struct.unpack_from('<I',d)[0]==ids[name]}==set(handles)
        print('departure relayed',name,flush=True)
    try:
        if probe:
            started=time.monotonic()
            handles['Probe']=connect(addr,0,None)
            tx('Probe',1,struct.pack('<64sI32s',b'Probe',17,config['password'].encode()))
            detail=call('GetDetailedConnectionStatus',I,U,P,I)
            buf=C.create_string_buffer(16384)
            def outcome():
                if any(k==2 for _,k,_ in events):return True
                detail(handles['Probe'],buf,len(buf))
                return b'Timed out attempting to connect' in buf.value
            wait(11,outcome)
            if not any(k==2 for _,k,_ in events):
                print('GNS details',buf.value.decode(errors='replace')[:350],flush=True)
            print('accept',any(k==2 for _,k,_ in events),'elapsed',round(time.monotonic()-started,3),flush=True)
            return
        join('A',1,True);join('B',2,False);join('C',3,False)
        for phase,owner,paused in [('near','A',False),('menu','B',True),('return','A',False)]:
            events.clear()
            for step in range(12):
                for i,name in enumerate(handles):
                    x=30000 if name=='C' and phase=='near' else 100*i+step
                    tx(name,10,struct.pack('<I4fI4fI6?',ids[name],x,10,1,0,2 if paused and name=='A' else 0,0,0,0,0,60,True,False,False,False,False,False))
                tx(owner,50,struct.pack('<I5f3?BfI',0x1234,step,20,1,0,30,True,False,False,1,100,ids[owner]))
                wait(.05)
            wait(.15)
            pos=[(a,struct.unpack_from('<I',d)[0],struct.unpack_from('<I',d,20)[0],struct.unpack_from('<f',d,4)[0]) for a,k,d in events if k==10]
            npc=[(a,struct.unpack_from('<I',d,32)[0]) for a,k,d in events if k==50]
            print(phase,'positions',len(pos),'/72 npc',len(npc),'/24',flush=True)
            assert {(a,p) for a,p,f,x in pos}=={(a,p) for a in handles for p in ids.values() if p!=ids[a]}
            assert all(f==(2 if paused and p==ids['A'] else 0) for a,p,f,x in pos)
            assert all((x>20000)==(phase=='near') for a,p,f,x in pos if p==ids['C'])
            assert set(npc)=={(a,ids[owner]) for a in handles if a!=owner}
        for sender,kind,payload in [
            ('B',108,struct.pack('<II44s',0,0x1800b1,b'meleeattackLeftStart')),
            ('B',61,struct.pack('<IIfI',0,ids['C'],6.7,0x1800b1)),
            ('A',80,struct.pack('<IIHBB',0,0x1cc2a,0,0,0))]:
            events.clear()
            tx(sender,kind,payload)
            wait(.4)
            observed=sorted((a,k,d) for a,k,d in events if k in (108,61,80))
            expected=struct.pack('<I',ids[sender])+payload[4:]
            print('relay',kind,[(a,k,len(d)) for a,k,d in observed],flush=True)
            assert observed==sorted((a,kind,expected) for a in handles if a!=sender)
        events.clear()
        for owner in ['A','B']:
            tx(owner,50,struct.pack('<I5f3?BfI',0x1234,10 if owner=='A' else 500,0,1,0,0,False,False,False,0,100,ids[owner]))
        wait(.3)
        conflict=[(struct.unpack_from('<If',d),struct.unpack_from('<I',d,32)[0]) for a,k,d in events if a=='C' and k==50]
        print('C received conflicting states (formId,x),owner:',conflict,flush=True)
        assert set(conflict)=={((0x1234,10.),ids['A']),((0x1234,500.),ids['B'])}
        leave('A');join('A',3,True);leave('C');join('C',3,False)
        leave('B');leave('C');leave('A')
    finally:
        for h in handles.values():close(h,0,b'end',False)
        fn('GameNetworkingSockets_Kill',None)()
def run(stall=False,modified=False):
    assert BIN.resolve()==BIN and (BIN/'GameNetworkingSockets.dll').is_file()
    with tempfile.TemporaryDirectory(prefix='session-check-',dir=ROOT) as td:
        work=Path(td).resolve()
        assert work.parent==ROOT
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        config={'ip':'127.0.0.1','port':port,'player-limit':3,'run-as-service':False,'log-location':'NONE','master-server':'','password':secrets.token_hex(12),'world-owner':'','server-name':'LocalTest'}
        exe=Path(os.environ.get('RELAY_EXE',BIN/'CoopRelayServer.exe')) if modified else BIN/'FathersFalloutServer.exe'
        assert exe.resolve()==exe and exe.is_file()
        if modified: config['log-location']='./test.log'
        (work/'config.json').write_text(json.dumps(config))
        opts=dict(cwd=work,env=dict(os.environ,TEMP=td,TMP=td,PATH=str(BIN)+os.pathsep+os.environ['PATH']),creationflags=subprocess.CREATE_NO_WINDOW)
        with subprocess.Popen([exe,'--dedicated'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,**opts) as server:
            reader=None
            lines=[]
            try:
                time.sleep(.7)
                assert server.poll() is None
                if stall:
                    # Local only. Hold the test stdout pipe unread, then drain and retry.
                    import threading
                    def probe():
                        data=subprocess.check_output([sys.executable,'-B',Path(__file__).resolve(),'probe'],timeout=15,**opts)
                        print(data.decode().strip(),flush=True)
                        return b'accept True' in data
                    assert probe()
                    commands=400 if modified and '--overflow' in sys.argv else 20
                    server.stdin.write(b'help\n'*commands)
                    server.stdin.flush()
                    time.sleep(.4)
                    blocked=not probe()
                    if modified:
                        assert (work/'test.log').stat().st_size>4096
                        import msvcrt
                        available=C.c_uint32()
                        assert C.windll.kernel32.PeekNamedPipe(C.c_void_p(msvcrt.get_osfhandle(server.stdout.fileno())),None,0,None,C.byref(available),None)
                        print('unread console bytes',available.value,'file bytes', (work/'test.log').stat().st_size,flush=True)
                        assert available.value>0
                    reader=threading.Thread(target=lambda:lines.extend(server.stdout),daemon=True)
                    reader.start()
                    time.sleep(.7)
                    recovered=probe()
                    print('blocked',blocked,'recovered',recovered)
                    assert blocked==(not modified) and recovered
                    return
                client=subprocess.run([sys.executable,'-B',Path(__file__).resolve(),'clients'],capture_output=True,timeout=17,**opts)
                print(client.stdout.decode(errors='replace'),client.stderr.decode(errors='replace'))
                client.check_returncode()
            finally:
                try:
                    if reader:
                        server.stdin.write(b'list\nstop\n')
                        server.stdin.flush()
                        server.wait(timeout=3)
                        reader.join(2)
                        output=b''.join(lines)
                    else: output=server.communicate(b'list\nstop\n',timeout=3)[0]
                except subprocess.TimeoutExpired:
                    server.kill();output=server.communicate()[0]
                print('server exit',server.returncode,'warnings',output.count(b'warning'),'accept failures',output.count(b'Failed to accept connection'))
                print('temporary files',[(x.name,x.stat().st_size) for x in work.iterdir()])
                if modified and stall and 'commands' in locals():
                    recorded=(work/'test.log').read_bytes().count(b'Commands:')
                    print('help in file',recorded,'console',output.count(b'Commands:'))
                    assert recorded==commands
                for line in output.decode(errors='replace').splitlines():
                    if 'hosts the shared world this session' in line or 'Players connected:' in line: print(line)
                if server.returncode: raise RuntimeError('server exit')
if __name__=='__main__':
    if sys.argv[1:]==['clients']:test()
    elif sys.argv[1:]==['probe']:test(True)
    else:run('--stall' in sys.argv[1:],'--modified' in sys.argv[1:])
