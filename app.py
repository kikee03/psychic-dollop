import streamlit as st
import networkx as nx
from supabase import create_client
import json
import datetime
# 1. 초기 설정 및 DB 연결
st.set_page_config(page_title="SRI Intelligent System", layout="wide")

SUPABASE_URL = "https://udazxdhyhxkjtynndqvw.supabase.co"
SUPABASE_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InVkYXp4ZGh5aHhranR5bm5kcXZ3Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzMyODUxMjAsImV4cCI6MjA4ODg2MTEyMH0.izQPsOaq8GQAZ8fxIWU6dyT8XSDDntbx9gTofJAWwDQ" # ⚠️ 여기에 실제 키를 넣어주세요!

@st.cache_resource
def init_connection():
    return create_client(SUPABASE_URL, SUPABASE_KEY)

supabase = init_connection()

# --- [Engine] 최단 경로 계산 ---
def get_navigation(start_node, target_node):
    res = supabase.table('path_edge').select('*').execute()
    G = nx.Graph()
    for edge in res.data:
        G.add_edge(edge.get('from_shelf_id'), edge.get('to_shelf_id'), weight=edge.get('time_seconds'))
    try:
        path = nx.shortest_path(G, source=start_node, target=target_node, weight='weight')
        time = nx.shortest_path_length(G, source=start_node, target=target_node, weight='weight')
        return path, time
    except:
        return None, None

# --- [UI] 메인 화면 ---
st.title("📦 Smart-Route Inventory (SRI)")
tab_worker, tab_admin = st.tabs(["👷 작업자 모드", "⚙️ 관리자 POS 시뮬레이션"])
# 탭 정의 바로 아래에 이 코드를 넣어주세요!
if 'task_info' not in st.session_state:
    st.session_state.task_info = None
with tab_worker:
    st.subheader("🚀 실시간 작업 할당 시스템")
    worker_id = st.text_input("작업자 ID 입력", key="worker_input", placeholder="worker_01")
    
    if worker_id:
        # 1️⃣ [과거 로그 체크] 현재 세션에 작업이 없을 때만 과거의 미완료 로그를 뒤집니다.
        if not st.session_state.task_info:
            incomplete_log = supabase.table('movement_log')\
                .select("*, inventory(*, product!fk_inventory_product(product_name))")\
                .eq('worker_id', worker_id)\
                .eq('is_completed', False)\
                .execute()

            if incomplete_log.data:
                log_entry = incomplete_log.data[0]
                task = log_entry.get('inventory')
                if task:
                    st.warning(f"🔔 **미완료 작업 발견:** {worker_id}님, 하던 작업이 있습니다!")
                    st.info(f"📍 **위치:** {task.get('location_id')} | **상품:** {task.get('product', {}).get('product_name')} | **수량:** {task.get('need_refill')}개")
                    if st.button("✅ 지금 완료하기", key="resume_done"):
                        supabase.table('inventory').update({'need_refill': 0, 'is_restocking': False}).match({'barcode_id': task['barcode_id']}).execute()
                        supabase.table('movement_log').update({'is_completed': True}).match({'worker_id': worker_id, 'barcode_id': task['barcode_id'], 'is_completed': False}).execute()
                        st.success("완료되었습니다!")
                        st.rerun()
                st.divider()

        # 2️⃣ [새 작업 가져오기 버튼] 현재 할당된 작업이 없을 때만 버튼을 보여줍니다.
        # 2️⃣ [새 작업 가져오기 버튼]
        if not st.session_state.task_info:
            if st.button("내 작업 가져오기"):
                worker_check = supabase.table('worker').select('*').eq('worker_id', worker_id).execute()
                
                if not worker_check.data:
                    st.error(f"❌ '{worker_id}'님은 등록되지 않은 작업자입니다.")
                else:
                    # 💡 일단 빈 칸(need_refill)이 있는 물건은 다 가져옵니다.
                    res = supabase.table('inventory')\
                        .select("*, storage_location(*), product!fk_inventory_product(*)")\
                        .gt('need_refill', 0)\
                        .eq('is_restocking', False)\
                        .execute()
                    
                    if res.data:
                        valid_tasks = [] # 진짜로 창고에 물건이 있는 작업만 모을 리스트
                        
                        for item in res.data:
                            shelf = item['storage_location']
                            prod = item['product']
                            
                            # 1. 안전 장치 (크기 정보가 하나라도 없으면 임시로 용량 100으로 취급)
                            if not all([prod.get('width'), prod.get('depth'), prod.get('height'), shelf.get('width'), shelf.get('depth'), shelf.get('height')]):
                                max_capacity = 100
                            else:
                                # 2. 공간 기반 최대 진열 수량 계산 (소수점 버림 연산자 // 사용)
                                w_count = shelf['width'] // prod['width']
                                d_count = shelf['depth'] // prod['depth']
                                h_count = shelf['height'] // prod['height']
                                max_capacity = w_count * d_count * h_count
                            
                            # 3. 창고 재고 추론 알고리즘
                            # 현재 매대에 깔려있는 수량 = 최대 용량 - 비어있는 칸
                            current_on_shelf = max_capacity - item['need_refill']
                            
                            # 창고에 있는 수량 = 총재고 - 매대에 있는 수량
                            warehouse_stock = item['total_qty'] - current_on_shelf
                            
                            # 💡 창고에 물건이 1개라도 남아있을 때만 유효한 작업으로 인정!
                            if warehouse_stock > 0:
                                # 창고에 남은 수량과 빈 칸 수량 중 '더 적은 값'만큼만 가져오라고 지시
                                actual_refill_amount = min(item['need_refill'], warehouse_stock)
                                item['actual_refill_amount'] = actual_refill_amount
                                valid_tasks.append(item)
                        
                        # 필터링 결과 진짜로 작업할 게 있다면?
                        if valid_tasks:
                            # 비어있는 칸이 아니라 "실제로 채울 수 있는 수량"이 많은 순으로 정렬
                            task = sorted(valid_tasks, key=lambda x: x['actual_refill_amount'], reverse=True)[0]
                            st.session_state.task_info = task
                            
                            supabase.table('inventory').update({'is_restocking': True}).match({'barcode_id': task['barcode_id']}).execute()
                            supabase.table('movement_log').insert({
                                'worker_id': worker_id, 
                                'barcode_id': task['barcode_id'], 
                                'start_location': "WAREHOUSE_1", 
                                'is_completed': False
                            }).execute()
                            st.rerun()
                        else:
                            # 매대는 비었지만, 창고에도 물건이 없을 때
                            st.error("🚨 매대에 빈 칸은 있지만, 창고에 보충할 재고가 하나도 없습니다! (발주 필요)")
                    else:
                        # 매대가 100% 꽉 찼을 때
                        st.info("🎉 현재 모든 매대가 꽉 차 있습니다. 휴식하세요!")

    # 3️⃣ [현재 작업 안내창] 할당된 작업이 있으면 정보를 띄워줍니다.
    if st.session_state.task_info:
        task = st.session_state.task_info
        st.divider()
        
        # 💡 상품명을 아주 크게 노출!
        p_name = task.get('product', {}).get('product_name', '알 수 없는 상품')
        
        st.error(f"📦 **창고에서 가져올 물건: [{p_name}]**") # 눈에 띄게 빨간색/굵게!
        
        # 구역명과 세부 위치를 친절하게 설명
        zone_info = task['storage_location'].get('shelf_id', '해당 구역')
        loc_id = task.get('location_id')
        
        st.warning(f"🔔 **작업 지시:** 창고에서 **{task.get('actual_refill_amount', task['need_refill'])}개**를 챙겨서 **{zone_info}** 구역의 **{loc_id}** 칸에 채우세요!")
        
        path, time = get_navigation("WAREHOUSE_1", zone_info)
        
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**🏃 최적 이동 경로**")
            st.code(" ➡️ ".join(path) if path else "경로 없음")
        with c2:
            st.metric("예상 시간", f"{time}초")
        
        if st.button("✅ 보충 완료", key="main_done"):
            # (기존 완료 처리 로직 동일...)
            supabase.table('inventory').update({'need_refill': 0, 'is_restocking': False}).match({'barcode_id': task['barcode_id']}).execute()
            supabase.table('movement_log').update({'is_completed': True}).match({'worker_id': worker_id, 'barcode_id': task['barcode_id'], 'is_completed': False}).execute()
            st.session_state.task_info = None
            st.success("수고하셨습니다! 다음 작업을 기다려주세요.")
            st.rerun()
# --- [Section 2] 관리자 모드 (총재고 차감 및 보충 트리거) ---
with tab_admin:
    st.subheader("🛒 실시간 판매 (POS)")
    
    # 💡 수정 1: .order('location_id')를 추가해서 항상 일정한 순서로 화면에 나오게 고정!
    inv_res = supabase.table('inventory')\
        .select("*, product!fk_inventory_product(product_name)")\
        .order('location_id')\
        .execute()
    
    if inv_res.data:
        for item in inv_res.data:
            c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
            p_name = item.get('product', {}).get('product_name', '상품')
            
            c1.write(f"**{p_name}**")
            c2.write(f"총재고: {item['total_qty']}개")
            c3.write(f"비어있는 칸: {item['need_refill']}개")
            
            # 버튼에 바코드뿐만 아니라 매대 위치까지 포함해서 완벽히 구별!
            if c4.button("1개 판매", key=f"sale_{item['location_id']}_{item['barcode_id']}"):
                if item['total_qty'] > 0:
                    
                    # 💡 수정 2: 업데이트할 때 바코드와 위치(location_id)를 둘 다 조건으로 걸어 오발사 방지!
                    supabase.table('inventory').update({
                        'total_qty': item['total_qty'] - 1,
                        'need_refill': item['need_refill'] + 1
                    }).match({
                        'barcode_id': item['barcode_id'],
                        'location_id': item['location_id']
                    }).execute()
                    
                    st.rerun()
                else:
                    st.error("완전 품절입니다!")