package bhcore

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"net/url"
	"strings"
	"testing"
)

const (
	keyReality = "vless://11111111-2222-3333-4444-555555555555@nl.example.com:443?type=tcp&security=reality&pbk=Zk3T2lWJ2a6o8QIhZ8m7rQ6dR4y7vE1Lr4m2aGxXqFk&fp=chrome&sni=www.microsoft.com&sid=ab12&flow=xtls-rprx-vision#NL%20Reality"
	keyWS      = "vless://11111111-2222-3333-4444-555555555555@de.example.com:443?type=ws&security=tls&path=%2Fws%3Fed%3D2048&host=de.example.com&sni=de.example.com#DE%20WS"
	keyGRPC    = "vless://11111111-2222-3333-4444-555555555555@[2001:db8::1]:8443?type=grpc&security=tls&serviceName=grpc&sni=fi.example.com#FI"
	testConf   = "[Interface]\nPrivateKey = YNXtAzepDqRv9H52osJVDQnznT5AL11eh7Ow2sjmqVM=\nAddress = 10.8.1.2/32\nDNS = $PRIMARY_DNS, $SECONDARY_DNS\nJc = 4\nH1 = 1000-2000\n\n[Peer]\nPublicKey = 3kZ2bR8k6yQx3m0b5V3oVt4m9GZ1Yt5xkG2v8c0yN0Y=\nEndpoint = 192.0.2.10:51820\nAllowedIPs = 0.0.0.0/0\n"
)

func amneziaKey(t *testing.T) string {
	last, _ := json.Marshal(map[string]any{"config": testConf, "mtu": "1280"})
	data, _ := json.Marshal(map[string]any{"description": "Test NL", "dns1": "1.1.1.1", "dns2": "1.0.0.1",
		"containers": []any{map[string]any{"container": "amnezia-awg", "awg": map[string]any{"last_config": string(last)}}}})
	var z bytes.Buffer
	w := zlib.NewWriter(&z)
	w.Write(data)
	w.Close()
	raw := binary.BigEndian.AppendUint32(nil, uint32(len(data)))
	raw = append(raw, z.Bytes()...)
	return "vpn://" + base64.RawURLEncoding.EncodeToString(raw)
}

func TestParseInputAllKinds(t *testing.T) {
	var res ParsedInput
	text := strings.Join([]string{keyReality, keyWS, keyGRPC, amneziaKey(t), "https://sub.example.com/x",
		"vmess://abc", "vless://bad"}, "\n")
	if err := json.Unmarshal([]byte(ParseInput(text)), &res); err != nil {
		t.Fatal(err)
	}
	if len(res.Profiles) != 4 || len(res.Subscriptions) != 1 {
		t.Fatalf("профили %d, подписки %d, проблемы %v", len(res.Profiles), len(res.Subscriptions), res.Problems)
	}
	names := map[string]Profile{}
	for _, p := range res.Profiles {
		names[p.Name] = p
	}
	if names["NL Reality"].Kind != "vless" || names["Test NL"].Kind != "awg" || names["FI"].Summary == "" {
		t.Fatalf("профили: %+v", res.Profiles)
	}
	awg := names["Test NL"].Data
	if !strings.Contains(awg, "DNS = 1.1.1.1, 1.0.0.1") || !strings.Contains(awg, "MTU = 1280") {
		t.Fatalf("конфиг AmneziaWG: %q", awg)
	}
	if len(res.Problems) != 2 {
		t.Fatalf("проблемы: %v", res.Problems)
	}
	if VlessEndpoint(keyGRPC) != "[2001:db8::1]:8443" {
		t.Fatal(VlessEndpoint(keyGRPC))
	}
	// конфиг .conf целиком
	_ = json.Unmarshal([]byte(ParseInput(strings.ReplaceAll(testConf, "$PRIMARY_DNS, $SECONDARY_DNS", "1.1.1.1"))), &res)
	if len(res.Profiles) != 1 || res.Profiles[0].Name != "192.0.2.10" {
		t.Fatalf("conf: %+v", res)
	}
	// подписка в base64
	sub := base64.StdEncoding.EncodeToString([]byte(keyReality + "\n" + keyWS))
	var s struct{ Profiles []Profile }
	_ = json.Unmarshal([]byte(ParseSubscription(sub, "https://sub")), &s)
	if len(s.Profiles) != 2 || s.Profiles[0].Sub != "https://sub" {
		t.Fatalf("подписка: %+v", s)
	}
}

func TestOutboundsAndConfigs(t *testing.T) {
	var servers []map[string]any
	for _, k := range []string{keyReality, keyWS, keyGRPC} {
		vk, err := parseVless(k)
		if err != nil {
			t.Fatal(err)
		}
		servers = append(servers, vk.outbound(profileID("vless", k)))
	}
	ws := servers[1]["transport"].(map[string]any)
	if ws["path"] != "/ws" || ws["max_early_data"] != 2048 {
		t.Fatalf("ws: %v", ws)
	}
	vpn := buildVPNConfig(serverGroup(servers, autoTag), true, map[string]string{}, 9090, "s", nil, nil)
	if err := CheckConfig(vpn); err != nil {
		t.Fatalf("VPN: %v\n%s", err, vpn)
	}
	awg := buildVPNConfig([]map[string]any{{"type": "socks", "tag": "proxy", "server": "127.0.0.1",
		"server_port": 1080, "version": "5"}}, false, nil, 9090, "s", []string{"192.0.2.10"}, nil)
	if err := CheckConfig(awg); err != nil {
		t.Fatalf("AWG: %v", err)
	}
	suffix, exact := parseDomains([]string{"youtube.com", "^dns.google", "# x", "bad", "*.Discord.com"})
	if len(suffix) != 2 || len(exact) != 1 {
		t.Fatalf("домены: %v %v", suffix, exact)
	}
	for _, m := range []string{BypassTCP, BypassRecord, BypassDisorder, BypassRecordDisorder} {
		for _, all := range []bool{false, true} {
			cfg := buildBypassConfig(suffix, exact, all, m, 9090, "s", 18555)
			if err := CheckConfig(cfg); err != nil {
				t.Fatalf("обход %s/%v: %v", m, all, err)
			}
		}
		// обход вместе с VPN
		bp := &vpnBypass{suffix: suffix, exact: exact, method: m, desyncPort: 18555}
		cfg := buildVPNConfig(serverGroup(servers, autoTag), true, map[string]string{}, 9090, "s", nil, bp)
		if err := CheckConfig(cfg); err != nil {
			t.Fatalf("VPN+обход %s: %v\n%s", m, err, cfg)
		}
		if !strings.Contains(cfg, `"youtube.com"`) {
			t.Fatalf("VPN+обход %s: нет сайтов из списка", m)
		}
	}
	conf, ip, err := resolveAWGEndpoint(testConf)
	if err != nil || ip != "192.0.2.10" || !strings.Contains(conf, "Endpoint = 192.0.2.10:51820\n") {
		t.Fatalf("endpoint: %v %q", err, conf)
	}
}

func TestSubscriptionXrayJSONAndNotices(t *testing.T) {
	cfg := `[
	 {"remarks": "🇩🇪 Germany", "outbounds": [
	  {"protocol": "vless", "settings": {"vnext": [{"address": "de.example.com", "port": 443,
	    "users": [{"id": "11111111-2222-3333-4444-555555555555", "encryption": "none", "flow": "xtls-rprx-vision"}]}]},
	   "streamSettings": {"network": "tcp", "security": "reality", "realitySettings": {
	    "serverName": "www.microsoft.com", "publicKey": "Zk3T2lWJ2a6o8QIhZ8m7rQ6dR4y7vE1Lr4m2aGxXqFk", "shortId": "ab12", "fingerprint": "chrome"}}},
	  {"protocol": "freedom", "tag": "direct"}]},
	 {"remarks": "NL WS", "outbounds": [
	  {"protocol": "vless", "settings": {"vnext": [{"address": "1.2.3.4", "port": 8443,
	    "users": [{"id": "11111111-2222-3333-4444-555555555555"}]}]},
	   "streamSettings": {"network": "ws", "security": "tls", "tlsSettings": {"serverName": "cdn.example.com"},
	    "wsSettings": {"path": "/ws", "headers": {"Host": "cdn.example.com"}}}}]},
	 {"remarks": "trojan", "outbounds": [{"protocol": "trojan", "settings": {}}]},
	 {"remarks": "FI new", "outbounds": [{"protocol": "vless", "settings": {"address": "fi.example.com", "port": 443,
	    "id": "11111111-2222-3333-4444-555555555555", "encryption": "none"},
	   "streamSettings": {"network": "grpc", "security": "tls", "grpcSettings": {"serviceName": "g"}}}]}
	]`
	var s struct {
		Profiles []Profile
		Problems []string
		Notices  []string
	}
	_ = json.Unmarshal([]byte(ParseSubscription(cfg, "https://sub")), &s)
	if len(s.Profiles) != 3 || s.Profiles[0].Name != "🇩🇪 Germany" || s.Profiles[1].Name != "NL WS" ||
		s.Profiles[2].Name != "FI new" {
		t.Fatalf("xray json: %+v", s)
	}
	if len(s.Problems) != 1 || s.Problems[0] != "пропущено ключей других типов (не VLESS и не Hysteria2) (trojan): 1" {
		t.Fatalf("problems: %v", s.Problems)
	}
	de, err := parseVless(s.Profiles[0].Data)
	if err != nil || de.Security != "reality" || de.PublicKey == "" || de.Flow != "xtls-rprx-vision" {
		t.Fatalf("reality: %+v %v", de, err)
	}
	ws, err := parseVless(s.Profiles[1].Data)
	if err != nil || ws.Transport != "ws" || ws.Path != "/ws" || ws.Host != "cdn.example.com" {
		t.Fatalf("ws: %+v %v", ws, err)
	}
	// заглушка сервиса: «сервер» на 0.0.0.0 с сообщением в названии
	stub := "vless://11111111-2222-3333-4444-555555555555@0.0.0.0:1?type=tcp&security=none#" +
		url.PathEscape("Лимит устройств")
	s.Notices = nil
	_ = json.Unmarshal([]byte(ParseSubscription(stub, "https://sub")), &s)
	if len(s.Profiles) != 0 || len(s.Notices) != 1 || s.Notices[0] != "Лимит устройств" {
		t.Fatalf("stub: %+v", s)
	}
}

const keyHY2 = "hysteria2://p%40ss@de.example.com:443/?sni=de.example.com&obfs=salamander&obfs-password=salt&mport=20000-50000#DE%20Hysteria"

func TestHysteria2(t *testing.T) {
	k, err := parseVless(keyHY2)
	if err != nil || k.Protocol != "hysteria2" || k.UUID != "p@ss" || k.ObfsPassword != "salt" ||
		k.ServerPorts != "20000-50000" || k.Name != "DE Hysteria" || k.Port != 443 {
		t.Fatalf("hy2: %+v %v", k, err)
	}
	k2, err := parseVless("hy2://secret@1.2.3.4:443,5000-6000?insecure=1#x")
	if err != nil || k2.Port != 443 || k2.ServerPorts != "5000-6000" || !k2.Insecure {
		t.Fatalf("hy2 short: %+v %v", k2, err)
	}
	if VlessEndpoint(keyHY2) != "" {
		t.Fatal("UDP-сервер не пингуется по TCP")
	}
	vr, _ := parseVless(keyReality)
	servers := []map[string]any{vr.outbound("a"), k.outbound("b"), k2.outbound("c")}
	cfg := buildVPNConfig(serverGroup(servers, autoTag), true, map[string]string{}, 9090, "s", nil, nil)
	if err := CheckConfig(cfg); err != nil {
		t.Fatalf("VPN с Hysteria2: %v\n%s", err, cfg)
	}
	if !strings.Contains(cfg, `"type":"hysteria2"`) || !strings.Contains(cfg, `"20000:50000"`) {
		t.Fatalf("нет hysteria2 в конфиге: %s", cfg)
	}
	// Hysteria в Xray JSON (как его отдаёт Remnawave для Happ)
	sub := `[{"remarks": "DE Hysteria", "outbounds": [
	  {"protocol": "hysteria", "settings": {"version": 2, "address": "de.example.com", "port": 443},
	   "streamSettings": {"network": "hysteria", "security": "tls",
	    "tlsSettings": {"serverName": "de.example.com", "alpn": ["h3"]},
	    "hysteriaSettings": {"version": 2, "auth": "pw", "udphop": {"port": "20000-30000", "interval": 30}},
	    "finalmask": {"udp": [{"type": "salamander", "settings": {"password": "salt"}}]}}},
	  {"protocol": "freedom"}]},
	 {"remarks": "broken", "outbounds": [{"protocol": "hysteria", "settings": {"version": 2}}]}]`
	var s struct {
		Profiles []Profile
		Problems []string
	}
	_ = json.Unmarshal([]byte(ParseSubscription(sub, "https://sub")), &s)
	if len(s.Profiles) != 1 || len(s.Problems) != 1 ||
		s.Problems[0] != "не удалось разобрать серверов Hysteria в формате Xray JSON: 1" {
		t.Fatalf("xray hysteria: %+v", s)
	}
	h, err := parseVless(s.Profiles[0].Data)
	if err != nil || h.UUID != "pw" || h.ObfsPassword != "salt" || h.ServerPorts != "20000-30000" ||
		h.HopInterval != 30 || h.SNI != "de.example.com" || h.Name != "DE Hysteria" {
		t.Fatalf("xray hysteria key: %+v %v", h, err)
	}
}

func TestTrojanAndShadowsocks(t *testing.T) {
	tr, err := parseVless("trojan://p%40ss@tr.example.com:443?type=ws&path=%2Fws&host=cdn.example.com&sni=cdn.example.com#Trojan")
	if err != nil || tr.Protocol != "trojan" || tr.UUID != "p@ss" || tr.Security != "tls" || tr.Transport != "ws" {
		t.Fatalf("trojan: %+v %v", tr, err)
	}
	ob := tr.outbound("t")
	if ob["type"] != "trojan" || ob["password"] != "p@ss" || ob["transport"] == nil || ob["tls"] == nil {
		t.Fatalf("trojan outbound: %v", ob)
	}
	ss, err := parseVless("ss://Y2hhY2hhMjAtaWV0Zi1wb2x5MTMwNTpzZWNyZXQ@198.51.100.7:8388/?plugin=obfs-local%3Bobfs%3Dhttp%3Bobfs-host%3Dexample.com#SS")
	if err != nil || ss.Method != "chacha20-ietf-poly1305" || ss.UUID != "secret" || ss.Port != 8388 || ss.Plugin != "obfs-local" ||
		ss.PluginOpts != "obfs=http;obfs-host=example.com" || ss.Name != "SS" {
		t.Fatalf("ss: %+v %v", ss, err)
	}
	if o := ss.outbound("s"); o["type"] != "shadowsocks" || o["plugin"] != "obfs-local" {
		t.Fatalf("ss outbound: %v", o)
	}
	s22, err := parseVless("ss://2022-blake3-aes-128-gcm:a2V5MTIzNDU2Nzg5MDEyMw%3D%3D@ss.example.com:443#2022")
	if err != nil || s22.UUID != "a2V5MTIzNDU2Nzg5MDEyMw==" {
		t.Fatalf("ss2022: %+v %v", s22, err)
	}
	legacy, err := parseVless("ss://" + base64.StdEncoding.EncodeToString([]byte("aes-256-gcm:pw@203.0.113.5:8000")) + "#old")
	if err != nil || legacy.Server != "203.0.113.5" || legacy.Port != 8000 || legacy.UUID != "pw" {
		t.Fatalf("ss legacy: %+v %v", legacy, err)
	}
	if _, err := parseVless("ss://YWVzLTEyOC1jZmI6cGFzcw@h:8388#old"); err == nil {
		t.Fatal("устаревший шифр должен быть отвергнут")
	}
	servers := []map[string]any{tr.outbound("a"), ss.outbound("b"), s22.outbound("c")}
	cfg := buildVPNConfig(serverGroup(servers, autoTag), true, map[string]string{}, 9090, "s", nil, nil)
	if err := CheckConfig(cfg); err != nil {
		t.Fatalf("sing-box не принял настройки: %v\n%s", err, cfg)
	}
}
