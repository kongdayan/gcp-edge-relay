import { readfile, writefile, stat } from 'fs';
const base='__BASELINE_DIR__/';
const command=ARGV[0];
if (command=='build') {
    let ip=ARGV[1], cfg=ARGV[2], nft=ARGV[3];
    let c=json(readfile(base+'config.json'));
    let path='/etc/sing-box/.gcp-edge-meta.json';
    if ((stat(path).mode & 0777)!=0600) die('metadata permissions invalid\n');
    let m=json(readfile(path)), h=m.hysteria2, v=m.vless;
    if (!h.password || !h.obfs_password || !h.certificate_pem || !v.uuid || !v.public_key || !v.short_id) die('metadata incomplete\n');
    push(c.outbounds, {type:'hysteria2',tag:'gcp-tw-hy2',server:ip,server_ports:['30000:40000'],hop_interval:'30s',password:h.password,obfs:{type:'salamander',password:h.obfs_password},tls:{enabled:true,server_name:h.sni,certificate:[h.certificate_pem]}});
    push(c.outbounds, {type:'vless',tag:'gcp-tw-reality',server:ip,server_port:443,uuid:v.uuid,flow:'xtls-rprx-vision',tcp_fast_open:true,tls:{enabled:true,server_name:v.server_name,utls:{enabled:true,fingerprint:'chrome'},reality:{enabled:true,public_key:v.public_key,short_id:v.short_id}}});
    let found=false;
    for (let i=0;i<length(c.outbounds);i++) {
        let o=c.outbounds[i];
        if (o.tag=='proxy' && o.type=='selector') {
            let list=['gcp-tw-hy2','gcp-tw-reality'];
            for (let j=0;j<length(o.outbounds);j++) push(list,o.outbounds[j]);
            o.outbounds=list; o.default='gcp-tw-hy2'; found=true;
        }
    }
    if (!found) die('baseline selector missing\n');
    let original=readfile(base+'tproxy.nft');
    let anchor='meta l4proto { tcp, udp } meta mark set 0x1 counter tproxy ip to :2081';
    let pieces=split(original,anchor);
    if (length(pieces)!=2) die('baseline TProxy anchor is ambiguous\n');
    let rule='ip daddr '+ip+' return # GCP sync direct exemption\n\t\t';
    if (writefile(cfg,sprintf('%J\n',c))==null || writefile(nft,pieces[0]+rule+anchor+pieces[1])==null) die('write failed\n');
} else if (command=='auth') {
    let c=json(readfile(base+'config.json'));
    let secret=c.experimental.clash_api.secret;
    if (!secret) die('Clash authentication missing\n');
    if (writefile(ARGV[1],'header = '+sprintf('%J','Authorization: Bearer '+secret)+'\n')==null) die('write failed\n');
} else if (command=='status') {
    let c=json(readfile('/etc/sing-box/config.json')), ip='';
    for (let i=0;i<length(c.outbounds);i++) if(c.outbounds[i].tag=='gcp-tw-hy2') ip=c.outbounds[i].server;
    let api={};
    try { api=json(readfile(ARGV[1])); } catch(e) {}
    let selected=api.now || null;
    printf('%J\n',{ok:true,running:ARGV[2]=='1',api_ready:!!selected,selected:selected,gcp_mode:!!ip,gcp_ip:ip || null,mode:ip?'gcp-tw':'akamai'});
} else if (command=='selected') {
    let data=json(readfile(ARGV[1]));
    if (data.now!=ARGV[2]) exit(1);
} else { die('unsupported helper operation\n'); }
