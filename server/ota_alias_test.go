package main

import (
	"database/sql"
	"encoding/json"
	"strings"
	"testing"
	"time"
)

func TestParseOTAKeepsEvidenceOutOfCuratedUnits(t *testing.T) {
	for _, field := range []string{"sources", "units"} {
		call := NewCall()
		payload := `[{"src":123,"pos":0.25,"otaAlias":"Medic O'Brien / Médic"}]`
		if field == "units" {
			payload = `[{"id":123,"offset":0.25,"otaAlias":"Medic O'Brien / Médic"}]`
		}
		parseMultipartField(t, call, field, payload)
		if len(call.Units) != 1 || call.Units[0].OtaAlias != "Medic O'Brien / Médic" {
			t.Fatalf("%s lost OTA metadata: %#v", field, call.Units)
		}
		if len(call.Meta.UnitRefs) != 0 || len(call.Meta.UnitLabels) != 0 {
			t.Fatalf("OTA polluted curated unit metadata: %#v", call.Meta)
		}
		wire, err := json.Marshal(call)
		if err != nil || !strings.Contains(string(wire), `"otaAlias":"Medic O'Brien / Médic"`) {
			t.Fatalf("wire=%s error=%v", wire, err)
		}
	}
}

func TestOTARoundTripAndCuratedPrecedence(t *testing.T) {
	controller := newUnitIngestController(t)
	system := NewSystem()
	system.SystemRef = 1
	system.Label = "Test System"
	system.AutoPopulate = true
	system.Units.List = append(system.Units.List, &Unit{UnitRef: 123, Label: "Curated Medic"})
	talkgroup := NewTalkgroup()
	talkgroup.TalkgroupRef = 10
	talkgroup.Label = "Dispatch"
	result, err := controller.Database.Sql.Exec(`INSERT INTO "tags" ("label") VALUES ('Test tag')`)
	if err != nil {
		t.Fatal(err)
	}
	tagID, err := result.LastInsertId()
	if err != nil {
		t.Fatal(err)
	}
	talkgroup.TagId = uint64(tagID)
	system.Talkgroups.List = append(system.Talkgroups.List, talkgroup)
	controller.Systems.List = append(controller.Systems.List, system)
	if err := controller.Systems.Write(controller.Database); err != nil {
		t.Fatal(err)
	}
	if err := controller.Systems.Read(controller.Database); err != nil {
		t.Fatal(err)
	}
	system, _ = controller.Systems.GetSystemByRef(1)
	talkgroup, _ = system.Talkgroups.GetTalkgroupByRef(10)
	call := NewCall()
	call.System, call.Talkgroup = system, talkgroup
	call.Timestamp = time.Now()
	call.Audio, call.AudioFilename = make([]byte, 45), "test.wav"
	parseMultipartField(t, call, "sources", `[
        {"src":123,"pos":0.25,"otaAlias":"Medic O'Brien / Médic"},
        {"src":456,"pos":1,"otaAlias":"Engine 4"},
        {"src":789,"pos":2}]
    `)
	// Normal ingestion must not add the OTA-only UID 456 or rename UID 123.
	controller.IngestCall(call)
	if call.Id == 0 {
		t.Fatal("call was not stored")
	}
	if unit, ok := unitByRef(call.System, 123); !ok || unit.Label != "Curated Medic" {
		t.Fatalf("curated alias changed: %#v", unit)
	}
	if _, ok := unitByRef(call.System, 456); ok {
		t.Fatal("OTA alias entered curated list")
	}
	saved, err := controller.Calls.GetCall(call.Id)
	if err != nil {
		t.Fatal(err)
	}
	if len(saved.Units) != 3 || saved.Units[0].OtaAlias != "Medic O'Brien / Médic" || saved.Units[1].OtaAlias != "Engine 4" || saved.Units[2].OtaAlias != "" {
		t.Fatalf("replayed units=%#v", saved.Units)
	}
	live, _ := json.Marshal(call)
	replay, _ := json.Marshal(saved)
	var liveMap, replayMap map[string]any
	json.Unmarshal(live, &liveMap)
	json.Unmarshal(replay, &replayMap)
	liveSources, _ := json.Marshal(liveMap["sources"])
	replaySources, _ := json.Marshal(replayMap["sources"])
	if string(liveSources) != string(replaySources) {
		t.Fatalf("live %s != replay %s", liveSources, replaySources)
	}
	if strings.Contains(string(replaySources), `"src":789,"otaAlias"`) {
		t.Fatal("invented alias")
	}
}

func TestOTAMigrationPreservesLegacyHistory(t *testing.T) {
	conn, err := sql.Open("sqlite", ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetMaxOpenConns(1)
	_, err = conn.Exec(`CREATE TABLE "callUnits" ("callUnitId" integer PRIMARY KEY, "callId" integer, "offset" real, "unitRef" integer);
        INSERT INTO "callUnits" VALUES (1,2,0.25,123)`)
	if err != nil {
		t.Fatal(err)
	}
	db := &Database{Sql: conn}
	for i := 0; i < 2; i++ {
		if err := migrateCallOtaAlias(db); err != nil {
			t.Fatal(err)
		}
	}
	var uid int
	var alias string
	if err := conn.QueryRow(`SELECT "unitRef", "otaAlias" FROM "callUnits"`).Scan(&uid, &alias); err != nil {
		t.Fatal(err)
	}
	if uid != 123 || alias != "" {
		t.Fatalf("legacy row changed: %d %q", uid, alias)
	}
}

func TestInvalidOTAIsIgnored(t *testing.T) {
	for _, alias := range []string{"bad\x00name", strings.Repeat("x", 201)} {
		if validOtaAlias(alias) != "" {
			t.Fatalf("accepted invalid alias %q", alias)
		}
	}
	call := NewCall()
	parseMultipartField(t, call, "sources", `[{"src":0,"otaAlias":"Wrong"},{"src":456,"otaAlias":123},{"src":123.5,"otaAlias":"Wrong"}]`)
	for _, unit := range call.Units {
		if unit.OtaAlias != "" {
			t.Fatal("unbound alias accepted")
		}
	}
	wire, _ := json.Marshal(call)
	if strings.Contains(string(wire), "otaAlias") {
		t.Fatalf("empty OTA leaked: %s", wire)
	}
}
