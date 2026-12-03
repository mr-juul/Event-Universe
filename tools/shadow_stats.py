"""Print cross-source identity statistics for a shadow database. Usage: python tools/shadow_stats.py DB"""
import sqlite3
import sys

conn = sqlite3.connect(sys.argv[1])
print("cross-source matches (source, level, title, date):")
for row in conn.execute(
        "SELECT r.source_id, r.match_level, e.canonical_title, e.start_date, e.primary_source_id "
        "FROM event_source_records r JOIN events e USING (event_id) WHERE r.match_level > 0"):
    print("  ", row)
print("events with more than one source:", conn.execute(
    "SELECT COUNT(*) FROM (SELECT event_id FROM event_source_records GROUP BY event_id HAVING COUNT(*) > 1)"
).fetchone()[0])
print("cancelled:", conn.execute(
    "SELECT canonical_title, start_date, primary_source_id FROM events WHERE event_status = 'cancelled'").fetchall())
print("time precision by source:", conn.execute(
    "SELECT primary_source_id, time_precision, COUNT(*) FROM events GROUP BY 1, 2").fetchall())
print("same title, different date (possible date conflicts):")
for row in conn.execute(
        "SELECT a.canonical_title, a.start_date, a.primary_source_id, b.start_date, b.primary_source_id "
        "FROM events a JOIN events b ON a.normalized_title = b.normalized_title AND a.event_id < b.event_id "
        "AND a.start_date != b.start_date AND a.venue_id = b.venue_id"):
    print("  ", row)
