#include <assert.h>
#include "GC_and_WL_Unit_Base.h"
#include "Stats.h"
#include "../sim/Dbg_Buffer_Stats.h"


#if (DBG_STALL_COUNTERS)
#include <map>
#include <vector>
#include <algorithm>
#include <cmath>
#endif

namespace SSD_Components
{
	GC_and_WL_Unit_Base* GC_and_WL_Unit_Base::_my_instance;
	
	GC_and_WL_Unit_Base::GC_and_WL_Unit_Base(const sim_object_id_type& id,
		Address_Mapping_Unit_Base* address_mapping_unit, Flash_Block_Manager_Base* block_manager, TSU_Base* tsu, NVM_PHY_ONFI* flash_controller,
		GC_Block_Selection_Policy_Type block_selection_policy, double gc_threshold, bool preemptible_gc_enabled, double gc_hard_threshold,
		unsigned int channel_count, unsigned int chip_no_per_channel, unsigned int die_no_per_chip, unsigned int plane_no_per_die,
		unsigned int block_no_per_plane, unsigned int page_no_per_block, unsigned int sector_no_per_page, 
		bool use_copyback, double rho, unsigned int max_ongoing_gc_reqs_per_plane, bool dynamic_wearleveling_enabled, bool static_wearleveling_enabled, unsigned int static_wearleveling_threshold, int seed) :
		Sim_Object(id), address_mapping_unit(address_mapping_unit), block_manager(block_manager), tsu(tsu), flash_controller(flash_controller), force_gc(false),
		block_selection_policy(block_selection_policy), gc_threshold(gc_threshold),	use_copyback(use_copyback), 
		preemptible_gc_enabled(preemptible_gc_enabled), gc_hard_threshold(gc_hard_threshold),
		random_generator(seed), max_ongoing_gc_reqs_per_plane(max_ongoing_gc_reqs_per_plane),
		channel_count(channel_count), chip_no_per_channel(chip_no_per_channel), die_no_per_chip(die_no_per_chip), plane_no_per_die(plane_no_per_die),
		block_no_per_plane(block_no_per_plane), pages_no_per_block(page_no_per_block), sector_no_per_page(sector_no_per_page),
		dynamic_wearleveling_enabled(dynamic_wearleveling_enabled), static_wearleveling_enabled(static_wearleveling_enabled), static_wearleveling_threshold(static_wearleveling_threshold)
	{
		_my_instance = this;
		block_pool_gc_threshold = (unsigned int)(gc_threshold * (double)block_no_per_plane);
		if (block_pool_gc_threshold < 1)
			block_pool_gc_threshold = 1;
		block_pool_gc_hard_threshold = (unsigned int)(gc_hard_threshold * (double)block_no_per_plane);
		if (block_pool_gc_hard_threshold < 1)
			block_pool_gc_hard_threshold = 1;
		random_pp_threshold = (unsigned int)(rho * pages_no_per_block);
		if (block_pool_gc_threshold < max_ongoing_gc_reqs_per_plane)
			block_pool_gc_threshold = max_ongoing_gc_reqs_per_plane;

		for (unsigned int nCHIter = 0; nCHIter < channel_count; nCHIter++)
			for (unsigned int nChipIter = 0; nChipIter < chip_no_per_channel; nChipIter++)
				for (unsigned int nPlaneIter = 0; nPlaneIter < plane_no_per_die; nPlaneIter++)
					DebugMinFreeBlockCount[nCHIter][nChipIter][nPlaneIter] = 0xFFFFFFFF;
	}

#if (DBG_STALL_COUNTERS)
	void GC_and_WL_Unit_Base::Dbg_dump(bool final)
	{
		static sim_time_type next_dump = 0;
		if (!final)
		{
			if (Simulator->Time() < next_dump)
				return;
			next_dump = Simulator->Time() + 20 * (sim_time_type)ONE_SECOND;
		}
		size_t planes_low = 0, planes_gc_full = 0, ongoing_sum = 0, min_pool = (size_t)-1, max_ongoing = 0;
		for (unsigned int ch = 0; ch < _my_instance->channel_count; ch++)
			for (unsigned int cp = 0; cp < _my_instance->chip_no_per_channel; cp++)
				for (unsigned int d = 0; d < _my_instance->die_no_per_chip; d++)
					for (unsigned int pl = 0; pl < _my_instance->plane_no_per_die; pl++)
					{
						PlaneBookKeepingType* p = &(_my_instance->block_manager->plane_manager[ch][cp][d][pl]);
						size_t pool = p->Free_block_pool.size(), ongoing = p->Ongoing_erase_operations.size();
						ongoing_sum += ongoing;
						if (pool < min_pool) min_pool = pool;
						if (ongoing > max_ongoing) max_ongoing = ongoing;
						if (pool < _my_instance->max_ongoing_gc_reqs_per_plane) planes_low++;
						if (ongoing >= _my_instance->max_ongoing_gc_reqs_per_plane) planes_gc_full++;
						if (final && (pool < _my_instance->max_ongoing_gc_reqs_per_plane || ongoing > 0))
							std::cout << "DBG_PLANE ch " << ch << " chip " << cp << " plane " << pl << " free_blocks " << pool << " ongoing_gc " << ongoing
								<< " valid " << p->Valid_pages_count << " invalid " << p->Invalid_pages_count << " free_pages " << p->Free_pages_count << std::endl;
					}
		std::cout << (final ? "DBG_FINAL" : "DBG_STALL") << " t_s " << Simulator->Time() / 1000000000ULL
			<< " gc_postponed " << gnDbgGCPostponed << " gc_resumed " << gnDbgGCResumed << " ongoing_gc_sum " << ongoing_sum << " max " << max_ongoing
			<< " planes_gc_full " << planes_gc_full << " planes_low_pool " << planes_low << " min_pool " << min_pool
			<< " parked_w " << gnDbgParkedWrite << " parked_r " << gnDbgParkedRead << " deleted_w " << gnDbgDeletedWrite << " deleted_r " << gnDbgDeletedRead
			<< " deleted_w_sectors " << gnDbgDeletedWriteSectors << " overfull_waiting " << gnDbgOverfullWaiting
			<< " bp_depth " << gnDbgBackPressureDepth << " bp_limit " << gnDbgBackPressureLimit << std::endl;
	}
#endif

#if (DBG_STALL_COUNTERS)
	static std::map<uint64_t, std::pair<sim_time_type, unsigned int>> sDbgGcStart;//block key -> (GC start time, valid pages to move)
	static std::vector<sim_time_type> sDbgGcLatency;//GC start -> erase completion (ns)
	static std::vector<unsigned int> sDbgGcValid;//valid pages of each victim at GC start
	static sim_time_type sDbgFirstGc = INVALID_TIME;
	static size_t sDbgUntrackedErases = 0;
	static uint64_t dbg_block_key(const NVM::FlashMemory::Physical_Page_Address& a)
	{
		return ((((uint64_t)a.ChannelID * 64 + a.ChipID) * 8 + a.DieID) * 64 + a.PlaneID) * 65536 + a.BlockID;
	}
	void GC_and_WL_Unit_Base::Dbg_gc_started(const NVM::FlashMemory::Physical_Page_Address& block_address, unsigned int valid_pages)
	{
		if (sDbgFirstGc == INVALID_TIME) sDbgFirstGc = Simulator->Time();
#if (DBG_BUFFER_STATS)
		gnDbgGCStarted++;
#endif
		sDbgGcStart[dbg_block_key(block_address)] = std::make_pair(Simulator->Time(), valid_pages);
	}
	void GC_and_WL_Unit_Base::Dbg_gc_erased(const NVM::FlashMemory::Physical_Page_Address& block_address)
	{
		auto it = sDbgGcStart.find(dbg_block_key(block_address));
		if (it == sDbgGcStart.end()) { sDbgUntrackedErases++; return; }
		sDbgGcLatency.push_back(Simulator->Time() - it->second.first);
		sDbgGcValid.push_back(it->second.second);
		sDbgGcStart.erase(it);
	}
	void GC_and_WL_Unit_Base::Dbg_plane_snapshot(const char* tag)
	{
		double sv = 0, si = 0, sf = 0, sb = 0; size_t n = 0, minb = (size_t)-1, maxb = 0;
		for (unsigned int ch = 0; ch < _my_instance->channel_count; ch++)
			for (unsigned int cp = 0; cp < _my_instance->chip_no_per_channel; cp++)
				for (unsigned int d = 0; d < _my_instance->die_no_per_chip; d++)
					for (unsigned int pl = 0; pl < _my_instance->plane_no_per_die; pl++)
					{
						PlaneBookKeepingType* p = &(_my_instance->block_manager->plane_manager[ch][cp][d][pl]);
						size_t fb = p->Free_block_pool.size();
						std::cout << "DBG_PLANE_" << tag << " ch " << ch << " chip " << cp << " plane " << pl << " valid " << p->Valid_pages_count << " invalid " << p->Invalid_pages_count
							<< " free_pages " << p->Free_pages_count << " free_blocks " << fb << std::endl;
						sv += p->Valid_pages_count; si += p->Invalid_pages_count; sf += p->Free_pages_count; sb += fb; n++;
						if (fb < minb) minb = fb; if (fb > maxb) maxb = fb;
					}
		std::cout << "DBG_PLANES_" << tag << " t_ns " << Simulator->Time() << " planes " << n << " mean_valid " << sv / n << " mean_invalid " << si / n << " mean_free_pages " << sf / n
			<< " free_blocks mean " << sb / n << " min " << minb << " max " << maxb << std::endl;
	}
#if (DBG_BUFFER_STATS)
	void GC_and_WL_Unit_Base::Dbg_window(bool final)
	{
		size_t fb_min = (size_t)-1; double fb_sum = 0; size_t n = 0, ongoing = 0;
		for (unsigned int ch = 0; ch < _my_instance->channel_count; ch++)
			for (unsigned int cp = 0; cp < _my_instance->chip_no_per_channel; cp++)
				for (unsigned int d = 0; d < _my_instance->die_no_per_chip; d++)
					for (unsigned int pl = 0; pl < _my_instance->plane_no_per_die; pl++)
					{
						PlaneBookKeepingType* p = &(_my_instance->block_manager->plane_manager[ch][cp][d][pl]);
						size_t fb = p->Free_block_pool.size(); fb_sum += fb; n++; if (fb < fb_min) fb_min = fb;
						ongoing += p->Ongoing_erase_operations.size();
					}
		long double bp_area, ring_area; size_t bp_wmax; unsigned int ring_wmax; sim_time_type bp_lim, pend;
		Dbg_buffer_cumulative(bp_area, bp_wmax, ring_area, ring_wmax, bp_lim, pend);
		std::cout << (final ? "DBG_WIN_FINAL" : "DBG_WIN") << " t_ns " << Simulator->Time()
			<< " host_write_pages " << gnDbgHostWritePages << " coalesce_cache_hit " << gnDbgCoalesceCacheHit << " coalesce_ring_dup " << gnDbgCoalesceRingDup
			<< " flushed_pages " << gnDbgFlushedWritePages << " evicted_pages " << gnDbgEvictWritePages << " user_prog_done " << gnDbgCompletedWritePages
			<< " gc_write_done " << gnDbgGCWritePagesDone << " gc_started " << gnDbgGCStarted << " gc_exec " << Stats::Total_gc_executions
			<< " prog_cmd " << Stats::IssuedProgramCMD << " mp_prog_cmd " << Stats::IssuedMultiplaneProgramCMD
			<< " erase_cmd " << Stats::IssuedEraseCMD << " mp_erase_cmd " << Stats::IssuedMultiplaneEraseCMD
			<< " gc_postponed " << gnDbgGCPostponed << " gc_resumed " << gnDbgGCResumed << " ongoing_gc " << ongoing
			<< " free_blocks_min " << fb_min << " free_blocks_mean " << fb_sum / n << " leaked_sectors " << gnDbgDeletedWriteSectors
			<< " parked_w " << gnDbgParkedWrite << " redispatched " << gnDbgRedispatchedWrite << " overfull_waiting " << gnDbgOverfullWaiting
			<< " bp_area " << (double)bp_area << " bp_window_max " << bp_wmax << " bp_at_limit_ns " << bp_lim << " flush_pending_ns " << pend
			<< " ring_area " << (double)ring_area << " ring_window_max " << ring_wmax
			<< " ring_reject_pages " << gnDbgRingRejectTr << " ring_blocked_requests " << gnDbgRingBlockedReq << std::endl;
	}
#endif
	void GC_and_WL_Unit_Base::Dbg_gc_report()
	{
		std::vector<sim_time_type> l(sDbgGcLatency); std::sort(l.begin(), l.end());
		std::vector<unsigned int> v(sDbgGcValid); std::sort(v.begin(), v.end());
		auto q = [](size_t n, double f) { return n ? std::min(n - 1, (size_t)std::ceil(f * n) - (f * n > 0 ? 1 : 0)) : 0; };
		double sl = 0, svl = 0; for (auto x : l) sl += x; for (auto x : v) svl += x;
		std::cout << "DBG_GC completed " << l.size() << " still_open " << sDbgGcStart.size() << " untracked_erases " << sDbgUntrackedErases
			<< " first_gc_ns " << (sDbgFirstGc == INVALID_TIME ? 0 : sDbgFirstGc) << std::endl;
		if (l.size())
		{
			std::cout << "DBG_GC latency_us mean " << sl / l.size() / 1000 << " p50 " << l[q(l.size(), .5)] / 1000 << " p99 " << l[q(l.size(), .99)] / 1000
				<< " p99.9 " << l[q(l.size(), .999)] / 1000 << " max " << l.back() / 1000 << std::endl;
			std::cout << "DBG_GC victim_valid_pages mean " << svl / v.size() << " p10 " << v[q(v.size(), .1)] << " p50 " << v[q(v.size(), .5)] << " p90 " << v[q(v.size(), .9)]
				<< " max " << v.back() << " total_migrated_pages " << (size_t)svl << std::endl;
			size_t h[13] = { 0 }; for (auto x : v) h[std::min<size_t>(12, x / 64)]++;
			std::cout << "DBG_GC victim_valid_hist(64-page bins)"; for (int i = 0; i < 13; i++) std::cout << " " << i * 64 << ":" << h[i]; std::cout << std::endl;
		}
	}
#endif

	void GC_and_WL_Unit_Base::Setup_triggers()
	{
		Sim_Object::Setup_triggers();
		flash_controller->ConnectToTransactionServicedSignal(handle_transaction_serviced_signal_from_PHY);
	}

	void GC_and_WL_Unit_Base::handle_transaction_serviced_signal_from_PHY(NVM_Transaction_Flash* transaction)
	{
		PlaneBookKeepingType* pbke = &(_my_instance->block_manager->plane_manager[transaction->Address.ChannelID][transaction->Address.ChipID][transaction->Address.DieID][transaction->Address.PlaneID]);

		switch (transaction->Source)
		{
		case Transaction_Source_Type::USERIO:
		case Transaction_Source_Type::MAPPING:
		case Transaction_Source_Type::CACHE:
			switch (transaction->Type)
			{
			case Transaction_Type::READ:
				_my_instance->block_manager->Read_transaction_serviced(transaction->Address);
				break;
			case Transaction_Type::WRITE:
				_my_instance->block_manager->Program_transaction_serviced(transaction->Address);
				break;
			default:
				PRINT_ERROR("Unexpected situation in the GC_and_WL_Unit_Base function!")
			}
			if (_my_instance->block_manager->Block_has_ongoing_gc_wl(transaction->Address))
			{
				if (_my_instance->block_manager->Can_execute_gc_wl(transaction->Address)
#if (FIX_GC_RESUME_SUBMIT_ERASE)
					&& pbke->Blocks[transaction->Address.BlockID].Erase_transaction == NULL//resume a postponed GC only once
#endif
					)
				{
					NVM::FlashMemory::Physical_Page_Address gc_wl_candidate_address(transaction->Address);
					Block_Pool_Slot_Type* block = &pbke->Blocks[transaction->Address.BlockID];
					Stats::Total_gc_executions++;
					_my_instance->tsu->Prepare_for_transaction_submit();
					NVM_Transaction_Flash_ER* gc_wl_erase_tr = new NVM_Transaction_Flash_ER(Transaction_Source_Type::GC_WL, block->Stream_id, gc_wl_candidate_address);
					if (block->Current_page_write_index - block->Invalid_page_count > 0)//If there are some valid pages in block, then prepare flash transactions for page movement
					{
						//address_mapping_unit->Lock_physical_block_for_gc(gc_candidate_address);//Lock the block, so no user request can intervene while the GC is progressing
						NVM_Transaction_Flash_RD* gc_wl_read = NULL;
						NVM_Transaction_Flash_WR* gc_wl_write = NULL;
						for (flash_page_ID_type pageID = 0; pageID < block->Current_page_write_index; pageID++)
						{
							if (_my_instance->block_manager->Is_page_valid(block, pageID))
							{
								gc_wl_candidate_address.PageID = pageID;
								if (_my_instance->use_copyback)
								{
									gc_wl_write = new NVM_Transaction_Flash_WR(Transaction_Source_Type::GC_WL, block->Stream_id, _my_instance->sector_no_per_page * SECTOR_SIZE_IN_BYTE,
										NO_LPA, _my_instance->address_mapping_unit->Convert_address_to_ppa(gc_wl_candidate_address), NULL, 0, NULL, 0, INVALID_TIME_STAMP);
									gc_wl_write->ExecutionMode = WriteExecutionModeType::COPYBACK;
									_my_instance->tsu->Submit_transaction(gc_wl_write);
								}
								else
								{
									gc_wl_read = new NVM_Transaction_Flash_RD(Transaction_Source_Type::GC_WL, block->Stream_id, _my_instance->sector_no_per_page * SECTOR_SIZE_IN_BYTE,
										NO_LPA, _my_instance->address_mapping_unit->Convert_address_to_ppa(gc_wl_candidate_address), gc_wl_candidate_address, NULL, 0, NULL, 0, INVALID_TIME_STAMP);
									gc_wl_write = new NVM_Transaction_Flash_WR(Transaction_Source_Type::GC_WL, block->Stream_id, _my_instance->sector_no_per_page * SECTOR_SIZE_IN_BYTE,
										NO_LPA, NO_PPA, gc_wl_candidate_address, NULL, 0, gc_wl_read, 0, INVALID_TIME_STAMP);
									gc_wl_write->ExecutionMode = WriteExecutionModeType::SIMPLE;
									gc_wl_write->RelatedErase = gc_wl_erase_tr;
									gc_wl_read->RelatedWrite = gc_wl_write;
									_my_instance->tsu->Submit_transaction(gc_wl_read);//Only the read transaction would be submitted. The Write transaction is submitted when the read transaction is finished and the LPA of the target page is determined
								}
								gc_wl_erase_tr->Page_movement_activities.push_back(gc_wl_write);
							}
						}
					}
#if (DBG_STALL_COUNTERS)
					gnDbgGCResumed++;
#endif
					block->Erase_transaction = gc_wl_erase_tr;
#if (FIX_GC_RESUME_SUBMIT_ERASE)
					_my_instance->tsu->Submit_transaction(gc_wl_erase_tr);//executed by the TSU once all page movements of the block have finished
#endif
					_my_instance->tsu->Schedule();
				}
				else
				{
//					assert(false);
				}
			}


			return;
		}

		switch (transaction->Type)
		{
		case Transaction_Type::READ:
		{
			PPA_type ppa;
			MPPN_type mppa;
			page_status_type page_status_bitmap;
			if (pbke->Blocks[transaction->Address.BlockID].Holds_mapping_data)
			{
				_my_instance->address_mapping_unit->Get_translation_mapping_info_for_gc(transaction->Stream_id, (MVPN_type)transaction->LPA, mppa, page_status_bitmap);
				if (mppa == transaction->PPA)//There has been no write on the page since GC start, and it is still valid
				{
					_my_instance->tsu->Prepare_for_transaction_submit();
					((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite->write_sectors_bitmap = FULL_PROGRAMMED_PAGE;
					((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite->LPA = transaction->LPA;
					((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite->RelatedRead = NULL;
					_my_instance->address_mapping_unit->Allocate_new_page_for_gc(((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite, pbke->Blocks[transaction->Address.BlockID].Holds_mapping_data);
					_my_instance->tsu->Submit_transaction(((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite);
					_my_instance->tsu->Schedule();
				}
				else
					PRINT_ERROR("Inconsistency found when moving a page for GC/WL!")
			}
			else
			{
				_my_instance->address_mapping_unit->Get_data_mapping_info_for_gc(transaction->Stream_id, transaction->LPA, ppa, page_status_bitmap);
				if (ppa == transaction->PPA)//There has been no write on the page since GC start, and it is still valid
				{
					_my_instance->tsu->Prepare_for_transaction_submit();
					((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite->write_sectors_bitmap = page_status_bitmap;
					((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite->LPA = transaction->LPA;
					((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite->RelatedRead = NULL;
					_my_instance->address_mapping_unit->Allocate_new_page_for_gc(((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite, pbke->Blocks[transaction->Address.BlockID].Holds_mapping_data);
					_my_instance->tsu->Submit_transaction(((NVM_Transaction_Flash_RD*)transaction)->RelatedWrite);
					_my_instance->tsu->Schedule();
				}
				else
					PRINT_ERROR("Inconsistency found when moving a page for GC/WL!")
			}
			break;
		}
		case Transaction_Type::WRITE:
#if (DBG_BUFFER_STATS)
			gnDbgGCWritePagesDone++;
			DBG_WINDOW_CHECK();
#endif
			if (pbke->Blocks[((NVM_Transaction_Flash_WR*)transaction)->RelatedErase->Address.BlockID].Holds_mapping_data)
			{
				_my_instance->address_mapping_unit->Remove_barrier_for_accessing_mvpn(transaction->Stream_id, (MVPN_type)transaction->LPA);
				DEBUG(Simulator->Time() << ": MVPN=" << (MVPN_type)transaction->LPA << " unlocked!!");
			}
			else
			{
				_my_instance->address_mapping_unit->Remove_barrier_for_accessing_lpa(transaction->Stream_id, transaction->LPA);
				DEBUG(Simulator->Time() << ": LPA=" << (MVPN_type)transaction->LPA << " unlocked!!");
			}
			pbke->Blocks[((NVM_Transaction_Flash_WR*)transaction)->RelatedErase->Address.BlockID].Erase_transaction->Page_movement_activities.remove((NVM_Transaction_Flash_WR*)transaction);
			break;
		case Transaction_Type::ERASE:
#if (DBG_STALL_COUNTERS)
			Dbg_gc_erased(transaction->Address);
#endif
			pbke->Ongoing_erase_operations.erase(pbke->Ongoing_erase_operations.find(transaction->Address.BlockID));
			_my_instance->block_manager->Add_erased_block_to_pool(transaction->Address);
			_my_instance->block_manager->GC_WL_finished(transaction->Address);
			if (_my_instance->check_static_wl_required(transaction->Address))
				_my_instance->run_static_wearleveling(transaction->Address);
			_my_instance->address_mapping_unit->Start_servicing_writes_for_overfull_plane(transaction->Address);//Must be inovked after above statements since it may lead to flash page consumption for waiting program transactions

//			if (_my_instance->Stop_servicing_writes(transaction->Address))
//			if (pbke->Get_free_block_pool_size() <= 15)
#if (PGM_SUS_ENABLE || MLC_TLC_GC_THRESHOLD)
			if (pbke->Get_free_block_pool_size() <= 34)
#else
			if (pbke->Get_free_block_pool_size() <= 20)
#endif
			{
//				std::cout << "GC Trigger : " << transaction->Address.ChannelID << " : " << transaction->Address.ChipID << " : " << transaction->Address.PlaneID << " : " << pbke->Get_free_block_pool_size() << std::endl;
				_my_instance->Check_gc_required(pbke->Get_free_block_pool_size(), transaction->Address);
			}
			break;
		}
	}

	void GC_and_WL_Unit_Base::Start_simulation() {}

	void GC_and_WL_Unit_Base::Validate_simulation_config() {}

	void GC_and_WL_Unit_Base::Execute_simulator_event(MQSimEngine::Sim_Event* ev) {}

	GC_Block_Selection_Policy_Type GC_and_WL_Unit_Base::Get_gc_policy()
	{
		return block_selection_policy; 
	}

	unsigned int GC_and_WL_Unit_Base::Get_GC_policy_specific_parameter()
	{
		switch (block_selection_policy)
		{
		case GC_Block_Selection_Policy_Type::RGA:
			return rga_set_size;
		case GC_Block_Selection_Policy_Type::RANDOM_PP:
			return random_pp_threshold;
		}
		return 0;
	}

	unsigned int GC_and_WL_Unit_Base::Get_minimum_number_of_free_pages_before_GC()
	{
		return block_pool_gc_threshold;
		/*if (preemptible_gc_enabled)
			return block_pool_gc_hard_threshold;
		else return block_pool_gc_threshold;*/
	}

	bool GC_and_WL_Unit_Base::Use_dynamic_wearleveling()
	{
		return dynamic_wearleveling_enabled;
	}

	inline bool GC_and_WL_Unit_Base::Use_static_wearleveling()
	{
		return static_wearleveling_enabled;
	}
	
	bool GC_and_WL_Unit_Base::Stop_servicing_writes(const NVM::FlashMemory::Physical_Page_Address& plane_address)
	{
		bool bRet = false;
		PlaneBookKeepingType* pbke = &(_my_instance->block_manager->plane_manager[plane_address.ChannelID][plane_address.ChipID][plane_address.DieID][plane_address.PlaneID]);

		if (DebugMinFreeBlockCount[plane_address.ChannelID][plane_address.ChipID][plane_address.PlaneID] > (block_manager->Get_pool_size(plane_address)))
		{
			DebugMinFreeBlockCount[plane_address.ChannelID][plane_address.ChipID][plane_address.PlaneID] = block_manager->Get_pool_size(plane_address);
//			std::cout << "Min FREE BLK : " << plane_address.ChannelID << " : " << plane_address.ChipID << " : " << plane_address.PlaneID << " : " << block_manager->Get_pool_size(plane_address) << std::endl;
		}

		if (true == (block_manager->Get_pool_size(plane_address) < max_ongoing_gc_reqs_per_plane))
		{
			bRet = true;
		}
		return bRet;
	}

	bool GC_and_WL_Unit_Base::is_safe_gc_wl_candidate(const PlaneBookKeepingType* plane_record, const flash_block_ID_type gc_wl_candidate_block_id)
	{
		//The block shouldn't be a current write frontier
		for (unsigned int stream_id = 0; stream_id < address_mapping_unit->Get_no_of_input_streams(); stream_id++)
			if ((&plane_record->Blocks[gc_wl_candidate_block_id]) == plane_record->Data_wf[stream_id]
				|| (&plane_record->Blocks[gc_wl_candidate_block_id]) == plane_record->Translation_wf[stream_id]
				|| (&plane_record->Blocks[gc_wl_candidate_block_id]) == plane_record->GC_wf[stream_id])
				return false;

		//The block shouldn't have an ongoing program request (all pages must already be written)
		if (plane_record->Blocks[gc_wl_candidate_block_id].Ongoing_user_program_count > 0)
			return false;

		if (plane_record->Blocks[gc_wl_candidate_block_id].Has_ongoing_gc_wl)
			return false;

		return true;
	}

	inline bool GC_and_WL_Unit_Base::check_static_wl_required(const NVM::FlashMemory::Physical_Page_Address plane_address)
	{
		return static_wearleveling_enabled && (block_manager->Get_min_max_erase_difference(plane_address) >= static_wearleveling_threshold);
	}

	void GC_and_WL_Unit_Base::run_static_wearleveling(const NVM::FlashMemory::Physical_Page_Address plane_address)
	{
		PlaneBookKeepingType* pbke = block_manager->Get_plane_bookkeeping_entry(plane_address);
		flash_block_ID_type wl_candidate_block_id = block_manager->Get_coldest_block_id(plane_address);
		if (!is_safe_gc_wl_candidate(pbke, wl_candidate_block_id))
			return;

		NVM::FlashMemory::Physical_Page_Address wl_candidate_address(plane_address);
		wl_candidate_address.BlockID = wl_candidate_block_id;
		Block_Pool_Slot_Type* block = &pbke->Blocks[wl_candidate_block_id];

		//Run the state machine to protect against race condition
		block_manager->GC_WL_started(wl_candidate_block_id);
		pbke->Ongoing_erase_operations.insert(wl_candidate_block_id);
		address_mapping_unit->Set_barrier_for_accessing_physical_block(wl_candidate_address);//Lock the block, so no user request can intervene while the GC is progressing
		if (block_manager->Can_execute_gc_wl(wl_candidate_address))//If there are ongoing requests targeting the candidate block, the gc execution should be postponed
		{
			Stats::Total_wl_executions++;
			tsu->Prepare_for_transaction_submit();

			NVM_Transaction_Flash_ER* wl_erase_tr = new NVM_Transaction_Flash_ER(Transaction_Source_Type::GC_WL, pbke->Blocks[wl_candidate_block_id].Stream_id, wl_candidate_address);
			if (block->Current_page_write_index - block->Invalid_page_count > 0)//If there are some valid pages in block, then prepare flash transactions for page movement
			{
				NVM_Transaction_Flash_RD* wl_read = NULL;
				NVM_Transaction_Flash_WR* wl_write = NULL;
				for (flash_page_ID_type pageID = 0; pageID < block->Current_page_write_index; pageID++)
				{
					if (block_manager->Is_page_valid(block, pageID))
					{
						Stats::Total_page_movements_for_gc;
						wl_candidate_address.PageID = pageID;
						if (use_copyback)
						{
							wl_write = new NVM_Transaction_Flash_WR(Transaction_Source_Type::GC_WL, block->Stream_id, sector_no_per_page * SECTOR_SIZE_IN_BYTE,
								NO_LPA, address_mapping_unit->Convert_address_to_ppa(wl_candidate_address), NULL, 0, NULL, 0, INVALID_TIME_STAMP);
							wl_write->ExecutionMode = WriteExecutionModeType::COPYBACK;
							tsu->Submit_transaction(wl_write);
						}
						else
						{
							wl_read = new NVM_Transaction_Flash_RD(Transaction_Source_Type::GC_WL, block->Stream_id, sector_no_per_page * SECTOR_SIZE_IN_BYTE,
								NO_LPA, address_mapping_unit->Convert_address_to_ppa(wl_candidate_address), wl_candidate_address, NULL, 0, NULL, 0, INVALID_TIME_STAMP);
							wl_write = new NVM_Transaction_Flash_WR(Transaction_Source_Type::GC_WL, block->Stream_id, sector_no_per_page * SECTOR_SIZE_IN_BYTE,
								NO_LPA, NO_PPA, wl_candidate_address, NULL, 0, wl_read, 0, INVALID_TIME_STAMP);
							wl_write->ExecutionMode = WriteExecutionModeType::SIMPLE;
							wl_write->RelatedErase = wl_erase_tr;
							wl_read->RelatedWrite = wl_write;
							tsu->Submit_transaction(wl_read);//Only the read transaction would be submitted. The Write transaction is submitted when the read transaction is finished and the LPA of the target page is determined
						}
						wl_erase_tr->Page_movement_activities.push_back(wl_write);
					}
				}
			}
			block->Erase_transaction = wl_erase_tr;
			tsu->Submit_transaction(wl_erase_tr);

			tsu->Schedule();
		}
	}
}

#if (DBG_STALL_COUNTERS)
void Dbg_stall_dump(bool final) { SSD_Components::GC_and_WL_Unit_Base::Dbg_dump(final); }
#endif
#if (DBG_STALL_COUNTERS)
void Dbg_plane_snapshot(const char* tag) { SSD_Components::GC_and_WL_Unit_Base::Dbg_plane_snapshot(tag); }
void Dbg_gc_report() { SSD_Components::GC_and_WL_Unit_Base::Dbg_gc_report(); }
#endif
#if (DBG_BUFFER_STATS)
void Dbg_window_report() { gDbgNextWindow += DBG_WINDOW_NS; SSD_Components::GC_and_WL_Unit_Base::Dbg_window(false); }
void Dbg_window_final() { SSD_Components::GC_and_WL_Unit_Base::Dbg_window(true); }
#endif
