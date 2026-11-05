-- SYNTHETIC LOCAL FIXTURES ONLY. Deliberately includes a degraded source to test stale/error presentation.
\set ON_ERROR_STOP on
INSERT INTO monitoring.collection_status VALUES
 ('cost','ok',now(),now(),NULL),
 ('guardduty','ok',now(),now(),NULL),
 ('cloudtrail','error',now(),now()-interval '3h','AccessDeniedException');
INSERT INTO monitoring.aws_cost VALUES (current_date,12.34,true,now());
INSERT INTO monitoring.security_counts VALUES
 ('critical',0,now()),('high',1,now()),('medium',2,now()),('low',0,now()),('informational',0,now());
INSERT INTO monitoring.audit_counts VALUES ('ec2.amazonaws.com','DescribeInstances',42,now()-interval '1 day',now()-interval '3h');
