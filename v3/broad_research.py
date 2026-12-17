"""Opt-in research composition, with injected search/planning and no live backend.

Not a study-policy activation. Every released source is a development result.
"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import re
import uuid
from .source_gateway import FrozenSourceGateway, _digest, _write
from .source_discovery import validate_public_source_url, validate_discovery_result
from .source_relevance import assess as assess_relevance


class BroadResearchError(ValueError):
    pass


def passages(text, query, limit=12000):
    """Select complete paragraphs with neighbours, never cut a paragraph."""
    blocks=[m.span() for m in re.finditer(r'[^\n]+(?:\n(?!\s*\n)[^\n]+)*',text)]
    ranked=sorted(range(len(blocks)),key=lambda i:(-len(assess_relevance(text[slice(*blocks[i])],query)['matched_terms']),i))
    selected=[]
    for i in ranked:
        if not assess_relevance(text[slice(*blocks[i])],query)['allowed']:continue
        window=(blocks[max(0,i-1)][0],blocks[min(len(blocks)-1,i+1)][1])
        proposed=[]
        for start,end in sorted(selected+[window]):
            # Merge only overlapping windows or adjacent paragraphs. Include
            # their exact separators in both the source span and size bound.
            if proposed and (start<=proposed[-1][1] or not text[proposed[-1][1]:start].strip()):
                proposed[-1]=(proposed[-1][0],max(end,proposed[-1][1]))
            else:proposed.append((start,end))
        if sum(end-start for start,end in proposed)<=limit:selected=proposed
    return selected


def _fit_windows(existing, content, candidate, spans, query):
    """Keep complete context windows which fit the engine's actual bounds."""
    from .engine import _shared_reference_context
    ranked=sorted(spans,key=lambda span:(-len(assess_relevance(content['text'][slice(*span)],query)['matched_terms']),span[0]))
    kept=[];references=[]
    for start,end in ranked:
        reference={'id':content['source_id']+'-'+str(start)+'-'+str(end),
                   'title':candidate['title'],'url':candidate['url'],'text':content['text'][start:end]}
        try:_shared_reference_context(existing+references+[reference])
        except ValueError:continue
        kept.append((start,end));references.append(reference)
    ordered=sorted(zip(kept,references),key=lambda item:item[0][0])
    return [span for span,_ in ordered],[reference for _,reference in ordered]


class _CandidateGateway(FrozenSourceGateway):
    def __init__(self,*args,candidate_url,**kwargs):
        self.candidate_url=validate_public_source_url(candidate_url)
        super().__init__(*args,**kwargs)
    def _approved_source(self,canonical):
        try:validate_public_source_url(canonical)
        except ValueError:return None
        known=super()._approved_source(canonical)
        if known is not None:return known
        if canonical==self.candidate_url:
            return {'source_id':'discovery-'+_digest(canonical)[:24], 'url':canonical,
                    'kind':'background','content_sha256':None}
        return None


class BroadResearch:
    formal_evaluation_eligible = False
    def __init__(self, gateway, discovery, planner, cache, *, corpus_root=None,
                 fetcher=None, allow_network=False, max_sources=3, passage_limit=12000):
        if discovery.gateway is not gateway or not callable(planner):raise BroadResearchError('Use one bound gateway and explicit planner.')
        if type(max_sources) is not int or not 1<=max_sources<=5 or type(passage_limit) is not int or not 1000<=passage_limit<=50000:raise BroadResearchError('Invalid research bounds.')
        self.gateway,self.discovery,self.planner,self.cache=gateway,discovery,planner,cache
        self.corpus_root,self.fetcher,self.allow_network=corpus_root,fetcher,allow_network is True
        self.max_sources,self.passage_limit=max_sources,passage_limit
        self.binding=_digest({'policy':gateway.policy,'index':gateway.index})

    def _gateway(self,url,fetcher,*,fresh=False):
        policy=deepcopy(self.gateway.policy);policy['mode']='development';policy['discovery_hosts']=[]
        return _CandidateGateway(policy,deepcopy(self.gateway.index),root=self.gateway.root/'broad'/('check-'+uuid.uuid4().hex if fresh else 'retrieval'),
            candidate_url=url,fetcher=fetcher,allow_network=self.allow_network,corpus_root=self.corpus_root)

    def _check(self):
        if self.binding!=_digest({'policy':self.gateway.policy,'index':self.gateway.index}):raise BroadResearchError('Research policy changed.')

    def __call__(self,role,context):
        self._check()
        try:
            queries=self.planner(role,deepcopy(context))
            planning=deepcopy(getattr(self.planner,'last_planning_receipt',None))
            return self._research(role,context,queries,planning)
        except Exception as error:
            # Preserve the completed planner call if later discovery or source
            # construction fails. The engine stores this receipt separately;
            # exception text and cause remain unchanged.
            planning=getattr(self.planner,'last_planning_receipt',None)
            if planning is not None and getattr(error,'planning_receipt',None) is None:
                error.planning_receipt=deepcopy(planning)
            raise

    def _research(self,role,context,queries,planning):
        condition=context.get('condition','without_history')
        if type(queries) is not list or len(queries)>2 or any(type(q) is not str for q in queries):raise BroadResearchError('Planner must supply at most two explicit queries.')
        if not queries:
            result={'references':[], 'receipts':[]}
            if planning is not None:result['planning_receipt']=planning
            return result
        refs=[];receipts=[];audit=[];seen=set()
        for query in dict.fromkeys(queries):
            if len(seen)>=self.max_sources:break
            result=self.discovery.search(role,query,condition)
            validate_discovery_result(result,self.gateway,role,query,condition)
            audit.append(result['receipt'])
            for candidate in result['candidates']:
                url=validate_public_source_url(candidate['url'])
                if url in seen or len(seen)>=self.max_sources:continue
                seen.add(url);checked={};raw={}
                if len(url)>2048 or len(candidate['title'])>300:
                    audit.append({'decision':'withheld','reason':'source_metadata_exceeds_engine_capacity'});continue
                prototype=self._gateway(url,None)
                def screen(meta,body,cond,policy_hash):
                    final_url=validate_public_source_url(meta.get('final_url',url))
                    def cached_fetch(target,*_):
                        if target==url and final_url!=url:return {'redirect':final_url}
                        return {'url':final_url,'content_type':meta['content_type'],'body':body}
                    local=self._gateway(url,cached_fetch,fresh=True)
                    answer=local.retrieve(url,cond,query=query,title=candidate['title'],snippet=candidate['snippet'])
                    self._check()
                    if answer['decision']=='allowed' and answer.get('content',{}).get('content_sha256')!=sha256(body).hexdigest():
                        raise BroadResearchError('Screened bytes differ from supplied source.')
                    self._check()
                    checked['answer']=answer
                    return {'decision':answer['decision'],'content_sha256':sha256(body).hexdigest(),
                            'condition':cond,'policy_sha256':policy_hash}
                hit=self.cache.lookup(url,condition=condition,policy_sha256=prototype.policy_sha256,screen=screen)
                if hit['status']=='hit':answer=checked['answer']
                elif hit['status']=='miss':
                    def fetch(target,max_bytes,timeout):
                        if self.fetcher is not None:packet=self.fetcher(target,max_bytes,timeout)
                        else:packet=prototype._network_fetch(target,max_bytes,timeout)
                        raw['packet']=deepcopy(packet);return packet
                    active=self._gateway(url,fetch)
                    answer=active.retrieve(url,condition,query=query,title=candidate['title'],snippet=candidate['snippet'])
                    self._check()
                    if answer['decision']=='allowed' and 'packet' in raw and 'body' in raw['packet']:
                        packet=raw['packet']
                        self.cache.store(url,packet['body'],final_url=packet.get('url',url),content_type=packet['content_type'],
                            retrieved_at=datetime.now(timezone.utc).isoformat(),condition=condition,
                            policy_sha256=prototype.policy_sha256,screen=screen)
                else:
                    audit.append({'decision':'withheld','reason':'cached_source_failed_current_screen'});continue
                self._check()
                audit.append(answer['receipt'])
                if answer['decision']!='allowed':
                    receipts.append({'source_id':'withheld-'+_digest(url)[:20], 'status':answer['decision'], 'reason':answer['receipt']['reason'], 'policy_sha256':prototype.policy_sha256})
                    continue
                content=answer['content']
                relevance=assess_relevance(content['text'],query)
                audit.append({'source_id':content['source_id'],'relevance':relevance})
                if not relevance['allowed']:
                    audit.append({'decision':'withheld','reason':'insufficient_query_topic_body_match'});continue
                spans=passages(content['text'],query,self.passage_limit)
                if not spans:
                    audit.append({'decision':'withheld','reason':'no_complete_context_window_within_limit'});continue
                considered=len(spans)
                spans,proposed=_fit_windows(refs,content,{**candidate,'url':url},spans,query)
                if not spans:
                    audit.append({'decision':'withheld','reason':'selected_passages_exceed_engine_capacity'});continue
                for (start,end),reference in zip(spans,proposed):
                    identity=reference['id']
                    receipts.append({'source_id':identity,'status':'allowed','reason':'Screened source; selected complete context window; development only','policy_sha256':prototype.policy_sha256})
                    refs.append(reference)
                audit.append({'source_id':content['source_id'],'content_sha256':content['content_sha256'],
                    'selected_spans':spans,'source_characters':len(content['text']),
                    'passage_windows_considered':considered,'passage_windows_omitted':considered-len(spans),
                    'formal_evaluation_eligible':False,'scope':'selected complete paragraphs; check omitted context'})
        self._check()
        _write(self.gateway.root/'broad'/'audits'/(uuid.uuid4().hex+'.json'),{'role':role,'condition':condition,'development_only':True,'records':audit})
        result={'references':refs,'receipts':receipts}
        if planning is not None:result['planning_receipt']=planning
        return result
