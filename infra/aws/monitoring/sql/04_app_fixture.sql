-- SYNTHETIC LOCAL FIXTURES ONLY. Never run on production. The local script creates fresh fixture DBs.
\set ON_ERROR_STOP on
INSERT INTO chats(id,user_id,title) VALUES
 ('00000000-0000-0000-0000-000000000001','fixture-user-a','PRIVATE title that must not reach monitoring');
INSERT INTO messages(id,chat_id,role,text,job_id,status,created_at,finished_at,cost_usd) VALUES
 ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000001','user','PRIVATE prompt',NULL,'done',now()-interval '2h',NULL,NULL),
 ('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000001','agent','PRIVATE answer','fixture-done','done',now()-interval '2h',now()-interval '119 minutes',9.99),
 ('20000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000001','agent','','fixture-running','running',now()-interval '1 minute',NULL,NULL),
 ('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-000000000001','agent','','fixture-failed','failed',now()-interval '1h',now()-interval '59 minutes',0),
 ('20000000-0000-0000-0000-000000000004','00000000-0000-0000-0000-000000000001','agent','','fixture-cancelled','cancelled',now()-interval '30 minutes',now()-interval '29 minutes',NULL);
INSERT INTO llm_calls(anthropic_id,job_id,user_id,message_id,purpose,model,price_version,usd,created_at) VALUES
 ('fixture-response-1','fixture-done','fixture-user-a','20000000-0000-0000-0000-000000000001','agent','fixture-model','fixture',0.12,now()-interval '2h'),
 ('fixture-response-2','fixture-done','fixture-user-a','20000000-0000-0000-0000-000000000001','check','fixture-model','fixture',0.03,now()-interval '119 minutes'),
 ('fixture-response-3','fixture-running','fixture-user-a','20000000-0000-0000-0000-000000000002','agent','fixture-model','fixture',0.01,now()-interval '1 minute'),
 ('fixture-response-4','fixture-purged','fixture-user-b',NULL,'title','fixture-model','fixture',0.02,now()-interval '3h');
-- A duplicate retry is correctly ignored by the real ledger's unique anthropic_id constraint.
INSERT INTO llm_calls(anthropic_id,user_id,purpose,model,price_version,usd)
VALUES ('fixture-response-1','fixture-user-a','agent','fixture-model','fixture',0.12) ON CONFLICT DO NOTHING;
INSERT INTO query_runs(job_id,session_id,text,status,user_id,cost_usd,created_at,finished_at) VALUES
 ('fixture-done','PRIVATE session','PRIVATE prompt','failed','fixture-user-a',99,now()-interval '2h',now()-interval '119 minutes'),
 ('fixture-legacy','PRIVATE session','PRIVATE prompt','done','fixture-user-b',0.07,now()-interval '4h',now()-interval '239 minutes'),
 ('fixture-legacy-unknown','PRIVATE session','PRIVATE prompt','failed',NULL,NULL,now()-interval '5h',now()-interval '299 minutes');

