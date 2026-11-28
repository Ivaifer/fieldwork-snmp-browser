import org.snmp4j.*;
import org.snmp4j.smi.*;
import org.snmp4j.mp.SnmpConstants;
import org.snmp4j.transport.DefaultUdpTransportMapping;

/** Independent decoder/client. Only loopback and non-secret lab community. */
public class AuditClient {
    public static void main(String[] args) throws Exception {
        try (var snmp = new Snmp(new DefaultUdpTransportMapping())) {
            snmp.listen();
            var target = new CommunityTarget<UdpAddress>(
                new UdpAddress("127.0.0.1/" + args[0]), new OctetString("public"));
            target.setVersion(SnmpConstants.version2c);
            target.setTimeout(1500); target.setRetries(0);
            var request = new PDU(); request.setType(PDU.GET);
            for (int i=1; i<args.length; i++) request.add(new VariableBinding(new OID(args[i])));
            var event = snmp.send(request, target);
            if (event == null || event.getResponse() == null) throw new IllegalStateException("timeout");
            var response = event.getResponse();
            if (response.getErrorStatus() != 0) throw new IllegalStateException(response.getErrorStatusText());
            for (var vb : response.getVariableBindings()) {
                var v = vb.getVariable();
                System.out.println(vb.getOid() + "|" + v.getClass().getSimpleName() + "|" +
                    (v instanceof OctetString s ? s.toHexString() : v.toString()));
            }
        }
    }
}
