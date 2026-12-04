import java.io.*;
import java.util.*;
import org.snmp4j.*;
import org.snmp4j.mp.*;
import org.snmp4j.security.*;
import org.snmp4j.security.nonstandard.*;
import org.snmp4j.smi.*;
import org.snmp4j.transport.DefaultUdpTransportMapping;

/** Independent, loopback-only peer for interoperability tests. */
public class LoopbackAgent implements CommandResponder {
    static final String SYSTEM = "1.3.6.1.2.1.1.";
    static final String IF = "1.3.6.1.2.1.2.2.1.";
    static final String LAB = "1.3.6.1.4.1.8072.9999.";
    static final String SIGNED = "1.3.6.1.4.1.49791.200.0";
    final NavigableMap<OID,Variable> data = new TreeMap<>();
    int counterReads;
    final OctetString id;
    final Snmp snmp;
    final DefaultUdpTransportMapping udp;
    LoopbackAgent(int port, String engine, int boots, int engineTime, int count) throws Exception {
        id = OctetString.fromHexString(engine, ':');
        SecurityProtocols protocols = SecurityProtocols.getInstance().addDefaultProtocols();
        AuthenticationProtocol[] hashes = {new AuthMD5(), new AuthSHA(), new AuthHMAC128SHA224(), new AuthHMAC192SHA256(), new AuthHMAC256SHA384(), new AuthHMAC384SHA512()};
        PrivacyProtocol[] ciphers = {new PrivDES(), new PrivAES128(), new PrivAES192(), new PrivAES256(), new PrivAES192With3DESKeyExtension(), new PrivAES256With3DESKeyExtension()};
        for (AuthenticationProtocol h : hashes) protocols.addAuthenticationProtocol(h);
        for (PrivacyProtocol c : ciphers) protocols.addPrivacyProtocol(c);
        USM usm = new USM(protocols, id, boots);
        usm.addUser(new UsmUser(new OctetString("reader"), null, null, null, null));
        for (int i=0; i<hashes.length; i++) {
            usm.addUser(new UsmUser(new OctetString("auth"+i), hashes[i].getID(), new OctetString("auth-test-only"), null, null));
        }
        for (int i=0; i<ciphers.length; i++) {
            usm.addUser(new UsmUser(new OctetString("priv"+i), AuthHMAC192SHA256.ID, new OctetString("auth-test-only"), ciphers[i].getID(), new OctetString("priv-test-only")));
            if(i>=2) usm.addUser(new UsmUser(new OctetString("short"+i), AuthSHA.ID, new OctetString("auth-test-only"), ciphers[i].getID(), new OctetString("priv-test-only")));
        }
        MessageDispatcherImpl dispatcher = new MessageDispatcherImpl();
        dispatcher.addMessageProcessingModel(new MPv1());
        dispatcher.addMessageProcessingModel(new MPv2c());
        dispatcher.addMessageProcessingModel(new MPv3(usm));
        udp = new DefaultUdpTransportMapping(new UdpAddress("127.0.0.1/"+port));
        snmp = new Snmp(dispatcher, udp);
        snmp.setLocalEngine(id.getValue(), boots, engineTime);
        snmp.addCommandResponder(this);
        put(SYSTEM+"1.0", new OctetString("Fieldwork interoperability agent / SNMP4J"));
        put(SYSTEM+"2.0", new OID("1.3.6.1.4.1.8072"));
        put(SYSTEM+"3.0", new TimeTicks(846312));
        put(SYSTEM+"4.0", new OctetString("Network engineering"));
        put(SYSTEM+"5.0", new OctetString("loopback-lab"));
        put(SYSTEM+"6.0", new OctetString("Test rack"));
        put(SYSTEM+"7.0", new Integer32(72));
        put(SIGNED, new Integer32(0));
        for (int row=0; row<3; row++) {
            int slot=row==2?2:1;
            String portName=row==1?"eth2":"eth1";
            String suffix="."+slot;
            for (byte b : portName.getBytes(java.nio.charset.StandardCharsets.US_ASCII)) suffix+="."+(b&255);
            if (row!=1) put("1.3.6.1.4.1.49791.201.1.3"+suffix,new Integer32(10+row));
            put("1.3.6.1.4.1.49791.201.1.4"+suffix,new Integer32(row+1));
        }
        for(int i=1;i<=4;i++) {
            put(IF+"1."+i, new Integer32(i));
            put(IF+"2."+i, new OctetString("Ethernet"+i));
            put(IF+"3."+i, new Integer32(6));
            put(IF+"4."+i, new Integer32(1500));
            put(IF+"5."+i, new Gauge32(1000000000));
            put(IF+"7."+i, new Integer32(1));
            if(i!=3) put(IF+"8."+i, new Integer32(i==4?2:1));
            put(IF+"10."+i, new Counter32(813642*i));
        }
        for(int i=1;i<=count;i++) put(LAB+"1."+i,new Counter64(i*10000000001L));
        snmp.listen();
    }
    void put(String oid, Variable value) { data.put(new OID(oid),value); }
    VariableBinding next(OID oid) {
        var item=data.higherEntry(oid);
        return item==null ? new VariableBinding(oid,Null.endOfMibView) : new VariableBinding(item.getKey(),item.getValue());
    }
    public synchronized <A extends Address> void processPdu(CommandResponderEvent<A> e) {
        PDU request=e.getPDU();
        if(request==null || e.isProcessed()) return;
        if(e.getMessageProcessingModel()!=MPv3.ID && !new OctetString(e.getSecurityName()).equals(new OctetString("public"))) return;
        e.setProcessed(true);
        if(request.getType()==PDU.V1TRAP || request.getType()==PDU.TRAP || request.getType()==PDU.INFORM) {
            System.out.println("EVENT "+PDU.getTypeString(request.getType())+" "+e.getMessageProcessingModel()+" "+request.size()+" LAST "+request.get(request.size()-1).getVariable());
            if(request.getType()!=PDU.INFORM) return;
        }
        PDU reply=(PDU)request.clone();
        List<VariableBinding> values=new ArrayList<>();
        int error=0, pos=0;
        for(int j=0;j<request.size();j++) {
            VariableBinding vb=request.get(j);
            OID oid=vb.getOid();
            if(request.getType()==PDU.GET) {
                if(oid.equals(new OID(IF+"10.1"))) counterReads++;
                if(!data.containsKey(oid) && e.getMessageProcessingModel()==MPv1.ID) { error=PDU.noSuchName; pos=j+1; break; }
                values.add(new VariableBinding(oid,data.getOrDefault(oid,Null.noSuchInstance)));
            } else if(request.getType()==PDU.GETNEXT) {
                if(oid.startsWith(new OID(LAB+"2"))) values.add(new VariableBinding(oid,new Integer32(1)));
                else if(data.higherKey(oid)==null && e.getMessageProcessingModel()==MPv1.ID) { error=PDU.noSuchName; pos=j+1; break; }
                else values.add(next(oid));
            } else if(request.getType()==PDU.SET) {
                if(!oid.equals(new OID(SYSTEM+"5.0")) && !oid.equals(new OID(SYSTEM+"6.0")) && !oid.equals(new OID(SIGNED))) { error=e.getMessageProcessingModel()==MPv1.ID?PDU.readOnly:PDU.notWritable; pos=j+1; break; }
                if(oid.equals(new OID(SIGNED)) && !(vb.getVariable() instanceof Integer32)) { error=e.getMessageProcessingModel()==MPv1.ID?PDU.badValue:PDU.wrongType; pos=j+1; break; }
                values.add(vb);
            } else if(request.getType()==PDU.INFORM) values.add(vb);
        }
        if(request.getType()==PDU.SET && error==0) for(var vb:values) data.put(vb.getOid(),vb.getVariable());
        if(request.getType()==PDU.GETBULK) {
            int n=Math.min(request.getNonRepeaters(),request.size());
            for(int j=0;j<n;j++) values.add(next(request.get(j).getOid()));
            List<OID> cursors=new ArrayList<>();
            for(int j=n;j<request.size();j++) cursors.add(request.get(j).getOid());
            for(int i=0;i<request.getMaxRepetitions();i++) {
                for(int j=0;j<cursors.size();j++) {
                    var vb=next(cursors.get(j)); values.add(vb); cursors.set(j,vb.getOid());
                }
            }
        }
        reply.setType(PDU.RESPONSE);
        reply.setErrorStatus(error); reply.setErrorIndex(pos);
        if(error==0) reply.setVariableBindings(values);
        try { e.getMessageDispatcher().returnResponsePdu(e.getMessageProcessingModel(),e.getSecurityModel(),
            e.getSecurityName(),e.getSecurityLevel(),reply,e.getMaxSizeResponsePDU(),e.getStateReference(),new StatusInformation()); }
        catch(Exception ex) { ex.printStackTrace(System.err); }
    }
    void notifyPeer(String[] args) throws Exception {
        String version=args[1], kind=args[2];
        UdpAddress address=new UdpAddress("127.0.0.1/"+args[3]);
        Target<UdpAddress> target;
        PDU pdu;
        if(version.equals("v3")) {
            var user = new UserTarget<UdpAddress>();
            String username=args.length>4?args[4]:"priv1";
            user.setSecurityName(new OctetString(username));
            user.setSecurityLevel(username.startsWith("auth")?SecurityLevel.AUTH_NOPRIV:SecurityLevel.AUTH_PRIV);
            user.setVersion(SnmpConstants.version3); target=user; pdu=new ScopedPDU();
        } else {
            var comm=new CommunityTarget<UdpAddress>(address,new OctetString("public")); target=comm;
            comm.setVersion(version.equals("v1")?SnmpConstants.version1:SnmpConstants.version2c);
            pdu=version.equals("v1")?new PDUv1():new PDU();
        }
        target.setAddress(address); target.setTimeout(1500); target.setRetries(1);
        if(pdu instanceof PDUv1 trap) {
            trap.setType(PDU.V1TRAP); trap.setEnterprise(new OID("1.3.6.1.4.1.8072")); trap.setGenericTrap(6);
            trap.setSpecificTrap(9);trap.setTimestamp(6789);trap.setAgentAddress(new IpAddress("127.0.0.1"));
        } else {
            pdu.setType(kind.equals("Inform")?PDU.INFORM:PDU.TRAP);
            pdu.add(new VariableBinding(SnmpConstants.sysUpTime,new TimeTicks(6789)));
            pdu.add(new VariableBinding(SnmpConstants.snmpTrapOID,SnmpConstants.coldStart));
        }
        pdu.add(new VariableBinding(new OID(SYSTEM+"5.0"),new OctetString("peer-notification")));
        var reply=snmp.send(pdu,target);
        System.out.println("SENT "+(kind.equals("Inform")?(reply!=null && reply.getResponse()!=null && reply.getResponse().getErrorStatus()==0?"ACK":"TIMEOUT"):"TRAP"));
    }
    public static void main(String[] args) throws Exception {
        var agent=new LoopbackAgent(Integer.parseInt(args[0]),args[1],Integer.parseInt(args[2]),Integer.parseInt(args[3]),Integer.parseInt(args[4]));
        System.out.println("READY "+agent.udp.getListenAddress().getPort());
        try(var input=new BufferedReader(new InputStreamReader(System.in))) {
            String line;
            while((line=input.readLine())!=null && !line.equals("quit")) {
                if(line.startsWith("send ")) agent.notifyPeer(line.split(" "));
                if(line.equals("reads")) {
                    synchronized(agent) { System.out.println("READS "+agent.counterReads); }
                }
                if(line.startsWith("sample ")) {
                    String[] values=line.split(" ");
                    synchronized(agent) {
                        agent.put(IF+"10.1",new Counter32(Long.parseLong(values[1])));
                        agent.put(SYSTEM+"3.0",new TimeTicks(Long.parseLong(values[2])));
                        agent.put("1.3.6.1.2.1.31.1.1.1.19.1",new TimeTicks(Long.parseLong(values[3])));
                    }
                    System.out.println("SAMPLE");
                }
                if(line.startsWith("clock ")) {
                    String[] clock=line.split(" ");
                    agent.snmp.setLocalEngine(agent.id.getValue(),Integer.parseInt(clock[1]),Integer.parseInt(clock[2]));
                    System.out.println("CLOCK");
                }
            }
        } finally { agent.snmp.close(); }
    }
}

