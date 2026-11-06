-- SYNTHETIC LOCAL FIXTURES ONLY: three demo VMs (one stopped), 24 h of 5-minute samples, two buckets.
\set ON_ERROR_STOP on
INSERT INTO monitoring.collection_status VALUES ('fleet','ok',now(),now(),NULL) ON CONFLICT (source) DO NOTHING;
INSERT INTO monitoring.fleet_instances VALUES
 ('i-0aaaaaaaaaaaaaaa1','demo-search','i7ie.3xlarge','running',12,98304,now()-interval '9 days',now()),
 ('i-0aaaaaaaaaaaaaaa2','demo-app-1','t3.large','running',2,8192,now()-interval '4 days',now()),
 ('i-0aaaaaaaaaaaaaaa3','demo-lab','r7i.large','stopped',2,16384,now()-interval '2 days',now());
INSERT INTO monitoring.fleet_samples
SELECT now()-make_interval(mins => 5*s), i, n, m, p, v + 10*sin(s/7.0)
FROM generate_series(0,287) s, (VALUES
 ('i-0aaaaaaaaaaaaaaa1','demo-search','cpu_percent','',55.0),
 ('i-0aaaaaaaaaaaaaaa1','demo-search','mem_used_percent','',82.0),
 ('i-0aaaaaaaaaaaaaaa1','demo-search','disk_used_percent','/',40.0),
 ('i-0aaaaaaaaaaaaaaa1','demo-search','disk_used_percent','/mnt/nvme',91.0),
 ('i-0aaaaaaaaaaaaaaa2','demo-app-1','cpu_percent','',12.0),
 ('i-0aaaaaaaaaaaaaaa2','demo-app-1','mem_used_percent','',45.0),
 ('i-0aaaaaaaaaaaaaaa2','demo-app-1','disk_used_percent','/',63.0)) AS x(i,n,m,p,v);
INSERT INTO monitoring.fleet_samples VALUES
 (now(),'i-0aaaaaaaaaaaaaaa1','demo-search','disk_total_bytes','/',107374182400),
 (now(),'i-0aaaaaaaaaaaaaaa1','demo-search','disk_total_bytes','/mnt/nvme',7500000000000),
 (now(),'i-0aaaaaaaaaaaaaaa2','demo-app-1','disk_total_bytes','/',32212254720);
INSERT INTO monitoring.bucket_sizes VALUES
 ('demo-data-bucket','StandardStorage',2.3e12,1200000,now()-interval '1 day',now()),
 ('demo-data-bucket','StandardIAStorage',15.8e12,800000,now()-interval '1 day',now()),
 ('demo-ops-bucket','StandardStorage',4.2e9,3100,now()-interval '1 day',now());
